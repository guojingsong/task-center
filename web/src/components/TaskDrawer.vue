<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { CircleCheck, CircleCheckFilled, Close, CopyDocument, Loading } from "@element-plus/icons-vue";
import StateTag from "./StateTag.vue";
import { useTaskStore } from "../stores/task";
import { ApiError, curlForTransition } from "../api";
import { actionButtonType, canEditTask } from "../lib/rules";
import { fmtDateTime, fmtShort } from "../lib/format";
import { useIsMobile } from "../lib/viewport";
import type { ActionDef, Status, SubtaskNode, TaskEvent, TaskNode } from "../types";

const store = useTaskStore();
const emit = defineEmits<{ (e: "action", task: TaskNode, action: ActionDef): void }>();
const isMobile = useIsMobile();
/** 手机全屏抽屉，桌面 660px。 */
const drawerSize = computed(() => (isMobile.value ? "100%" : "660px"));

const open = computed({
  get: () => store.selectedId !== null,
  set: (v: boolean) => {
    if (!v) store.closeTask();
  },
});
const detail = computed(() => store.selected);
const task = computed(() => detail.value?.task ?? null);
const actions = computed<ActionDef[]>(() => (task.value ? store.actionsFor(task.value) : []));
const canEdit = computed(() => canEditTask(store.identity, task.value?.assignee ?? null));
const canManageAc = computed(() => canEdit.value && !!task.value && !["review", "accepted", "done", "cancelled"].includes(task.value.status));
const canCheckAc = computed(() => canEdit.value && !!task.value && ["started", "blocked"].includes(task.value.status));
/** A5：当前负责人或主控可转交（任务末态不可转）；A7：仅主控可显式回收占卡任务。 */
const isOwner = computed(() => store.identity.role === "owner");
const canHandoff = computed(
  () => !!task.value && !!task.value.assignee && !["done", "cancelled"].includes(task.value.status) && (isOwner.value || task.value.assignee === store.identity.id),
);
const canReap = computed(() => isOwner.value && !!task.value && !!task.value.assignee && ["started", "blocked"].includes(task.value.status));
const handoffCandidates = computed(() => store.agents.filter((a) => a.id !== task.value?.assignee));
const handoffEvents = computed(() => (detail.value?.events ?? []).filter((e) => e.type === "task.handed_off"));

const USAGE_LABELS: Record<string, string> = {
  input_tokens: "输入",
  cached_input_tokens: "缓存输入",
  output_tokens: "输出",
  reasoning_output_tokens: "推理输出",
  total_tokens: "合计",
};
const usageRows = computed(() => {
  const u = task.value?.usage;
  if (!u) return [];
  return Object.entries(u).map(([k, v]) => ({ key: k, label: USAGE_LABELS[k] || k, value: Number(v).toLocaleString("en-US") }));
});

const completingId = ref("");
const evidenceInput = ref("");
const testCmd = ref("");
const testExit = ref("");
const newSubtaskTitle = ref("");
const commentText = ref("");
const commentKind = ref<"comment" | "ruling">("comment");
const progressPercent = ref(0);
const progressMsg = ref("");
const progressUsageIn = ref("");
const progressUsageOut = ref("");
const busy = ref(false);
const localError = ref("");

/** 转交 / 回收弹窗 */
const handoffVisible = ref(false);
const handoffTo = ref("");
const handoffReason = ref("");
const handoffNote = ref("");
const reapVisible = ref(false);
const reapReason = ref("");
const reapForce = ref(false);

const STATUS_FALLBACK: Record<string, { label: string; color: string }> = {
  todo: { label: "待开始", color: "#64748b" },
  started: { label: "进行中", color: "#2563eb" },
  blocked: { label: "阻塞", color: "#dc2626" },
  review: { label: "待验收", color: "#d97706" },
  accepted: { label: "已验收", color: "#0891b2" },
  rejected: { label: "已退回", color: "#e11d48" },
  done: { label: "已完成", color: "#16a34a" },
  cancelled: { label: "已取消", color: "#94a3b8" },
};

function statusLabel(s?: Status | null): string {
  if (!s) return "—";
  return store.meta?.statuses.find((x) => x.value === s)?.label || STATUS_FALLBACK[s]?.label || s;
}

function statusColor(s?: Status | null): string {
  if (!s) return "#94a3b8";
  return store.meta?.statuses.find((x) => x.value === s)?.color || STATUS_FALLBACK[s]?.color || "#94a3b8";
}

function eventLabel(type: string): string {
  return store.meta?.event_labels?.[type] || type;
}

function eventColor(ev: TaskEvent): string {
  if (ev.type === "task.transitioned") return statusColor(ev.to_status);
  if (ev.type === "subtask.completed") return "#16a34a";
  if (ev.type === "subtask.reopened") return "#d97706";
  if (ev.type === "task.created") return "#3451b2";
  if (ev.type === "task.progress") return "#2563eb";
  if (ev.type === "task.updated") return "#7c3aed";
  if (ev.type === "task.handed_off") return "#0ea5e9";
  if (ev.type === "task.ruling") return "#7c3aed";
  if (ev.type === "task.reaped") return "#dc2626";
  if (ev.type === "task.synced") return "#0d9488";
  if (ev.type === "task.acceptance") return "#0891b2";
  if (ev.type === "task.comment") return "#64748b";
  return "#94a3b8";
}

function clearLocal(): void {
  localError.value = "";
}

function handleError(e: unknown): void {
  if (e instanceof ApiError) localError.value = e.message + (e.detail ? `（${JSON.stringify(e.detail)}）` : "");
  else localError.value = e instanceof Error ? e.message : String(e);
}

async function reopen(sub: SubtaskNode): Promise<void> {
  clearLocal();
  busy.value = true;
  try {
    await store.reopenSubtask(sub.id, "重开验收项");
    ElMessage.success(`已重开 ${sub.id}`);
  } catch (e) {
    handleError(e);
  } finally {
    busy.value = false;
  }
}

function startComplete(sub: SubtaskNode): void {
  clearLocal();
  completingId.value = sub.id;
  evidenceInput.value = sub.evidence || "";
  testCmd.value = sub.tests?.cmd || "";
  testExit.value = sub.tests?.exit_code !== undefined && sub.tests?.exit_code !== null ? String(sub.tests.exit_code) : "";
}

async function confirmComplete(sub: SubtaskNode): Promise<void> {
  clearLocal();
  // 可选测试证据（P-77）：{cmd, exit_code}；退出码非 0 由服务端拒绝（失败不记账）
  let tests: { cmd?: string; exit_code?: number } | undefined;
  const cmd = testCmd.value.trim();
  const exitRaw = testExit.value.trim();
  if (cmd || exitRaw !== "") {
    tests = {};
    if (cmd) tests.cmd = cmd;
    if (exitRaw !== "") {
      if (!/^-?\d+$/.test(exitRaw)) {
        localError.value = "测试退出码必须是整数（如 0）";
        return;
      }
      tests.exit_code = Number(exitRaw);
    }
  }
  const evidence = evidenceInput.value.trim();
  busy.value = true;
  try {
    await store.completeSubtask(sub.id, evidence, "", tests);
    completingId.value = "";
    evidenceInput.value = "";
    testCmd.value = "";
    testExit.value = "";
    if (evidence) ElMessage.success(`已完成 ${sub.id}`);
    else ElMessage.warning(`已勾选 ${sub.id}，但未填证据：提交验收前需补齐 evidence（证据门）`);
  } catch (e) {
    handleError(e);
  } finally {
    busy.value = false;
  }
}

async function removeSub(sub: SubtaskNode): Promise<void> {
  clearLocal();
  try {
    await ElMessageBox.confirm(`删除验收项「${sub.title}」？该操作会记入事件时间线。`, "删除验收项", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  busy.value = true;
  try {
    await store.deleteSubtask(sub.id);
    ElMessage.success("验收项已删除");
  } catch (e) {
    handleError(e);
  } finally {
    busy.value = false;
  }
}

async function addSub(): Promise<void> {
  clearLocal();
  const title = newSubtaskTitle.value.trim();
  if (!title || !task.value) return;
  busy.value = true;
  try {
    await store.addSubtask(task.value.id, title);
    newSubtaskTitle.value = "";
  } catch (e) {
    handleError(e);
  } finally {
    busy.value = false;
  }
}

async function submitComment(): Promise<void> {
  clearLocal();
  const msg = commentText.value.trim();
  if (!msg || !task.value) return;
  busy.value = true;
  try {
    const kind = commentKind.value;
    await store.comment(task.value.id, msg, kind);
    commentText.value = "";
    commentKind.value = "comment";
    ElMessage.success(kind === "ruling" ? "裁定已记入时间线" : "评论已发布");
  } catch (e) {
    handleError(e);
  } finally {
    busy.value = false;
  }
}

async function submitProgress(): Promise<void> {
  clearLocal();
  if (!task.value) return;
  // 可选用量（P-54 / B3）：留空即未知，不上报 0
  const usage: Record<string, number> = {};
  for (const [key, raw] of [
    ["input_tokens", progressUsageIn.value],
    ["output_tokens", progressUsageOut.value],
  ] as const) {
    const text = String(raw).trim();
    if (text === "") continue;
    if (!/^\d+$/.test(text)) {
      localError.value = `用量 ${key} 必须是非负整数（未知请留空，不要填 0 代替）`;
      return;
    }
    usage[key] = Number(text);
  }
  busy.value = true;
  try {
    await store.reportProgress(task.value.id, progressPercent.value, progressMsg.value.trim(), Object.keys(usage).length ? usage : undefined);
    progressMsg.value = "";
    progressUsageIn.value = "";
    progressUsageOut.value = "";
    ElMessage.success("进度已上报");
  } catch (e) {
    handleError(e);
  } finally {
    busy.value = false;
  }
}

function openHandoff(): void {
  clearLocal();
  handoffTo.value = handoffCandidates.value[0]?.id || "";
  handoffReason.value = "";
  handoffNote.value = "";
  handoffVisible.value = true;
}

async function confirmHandoff(): Promise<void> {
  clearLocal();
  if (!task.value) return;
  if (!handoffTo.value) {
    localError.value = "请选择接手执行体";
    return;
  }
  if (!handoffReason.value.trim()) {
    localError.value = "请填写转交原因（必填）";
    return;
  }
  busy.value = true;
  try {
    const d = await store.handoff(task.value.id, handoffTo.value, handoffReason.value.trim(), handoffNote.value.trim());
    handoffVisible.value = false;
    if ((d.warnings || []).includes("target_offline")) ElMessage.warning(`已转交给 ${handoffTo.value}，但接手人当前离线（target_offline 告警，不阻止转交）`);
    else ElMessage.success(`控制权已转交给 ${handoffTo.value}`);
  } catch (e) {
    handleError(e);
    ElMessage.error(e instanceof Error ? e.message : String(e));
  } finally {
    busy.value = false;
  }
}

function openReap(): void {
  clearLocal();
  reapReason.value = "";
  reapForce.value = false;
  reapVisible.value = true;
}

async function confirmReap(): Promise<void> {
  clearLocal();
  if (!task.value) return;
  busy.value = true;
  try {
    const d = await store.reap(task.value.id, reapReason.value.trim(), reapForce.value);
    reapVisible.value = false;
    if (d.already) ElMessage.info("该任务此前已被回收（幂等返回，未重复执行）");
    else ElMessage.success("已回收：任务回到待开始、负责人已清空，验收项与进度保留");
  } catch (e) {
    handleError(e);
    ElMessage.error(e instanceof Error ? e.message : String(e));
  } finally {
    busy.value = false;
  }
}

async function copyCurl(): Promise<void> {
  if (!task.value) return;
  const a = actions.value[0];
  const to: Status = a ? a.to : task.value.status;
  const text = curlForTransition(task.value, to, store.identity.id);
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success("已复制 curl 调用示例");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    ElMessage.success("已复制 curl 调用示例");
  }
}

function openTask(id: string): void {
  void store.selectTask(id);
}
</script>

<template>
  <el-drawer v-model="open" :size="drawerSize" :with-header="false" append-to-body class="task-drawer">
    <div v-if="detail && task" class="drawer">
      <header class="drawer__head" :style="{ '--st-color': task.status_color }">
        <div class="drawer__crumb">
          <template v-if="detail.mainline">
            <span class="crumb-item"><i class="crumb-dot" :style="{ background: detail.mainline.color }" />{{ detail.mainline.name }}</span>
          </template>
          <template v-if="detail.milestone">
            <span class="crumb-sep">/</span>
            <span class="crumb-item">{{ detail.milestone.name }}</span>
          </template>
        </div>
        <button class="drawer__close" aria-label="关闭" @click="store.closeTask()">
          <el-icon :size="16"><Close /></el-icon>
        </button>
        <div class="drawer__title-row">
          <span class="drawer__code">{{ task.id }}</span>
          <StateTag :status="task.status" :label="task.status_label" :color="task.status_color" />
          <span class="prio-tag" :style="{ color: task.priority_color, background: `${task.priority_color}14`, borderColor: `${task.priority_color}33` }">{{ task.priority }}</span>
          <span class="drawer__cat" :style="{ color: task.category_color, background: `${task.category_color}12`, borderColor: `${task.category_color}33` }" :title="task.category_desc">{{ task.category_label }}</span>
          <span v-if="task.source === 'v2-import'" class="drawer__source">V2 导入</span>
        </div>
        <h2 class="drawer__title">{{ task.title }}</h2>
        <div class="drawer__actions">
          <el-button
            v-for="a in actions"
            :key="a.verb"
            size="small"
            :type="actionButtonType(a)"
            :plain="!['submit', 'accept', 'merge'].includes(a.verb)"
            @click="emit('action', task, a)"
          >
            {{ a.label }}
          </el-button>
          <el-button v-if="canHandoff" size="small" plain @click="openHandoff">转交</el-button>
          <el-button v-if="canReap" size="small" type="danger" plain @click="openReap">回收</el-button>
          <span v-if="!actions.length && !canHandoff && !canReap" class="drawer__no-action">身份 {{ store.identity.id }} 当前无可执行动作</span>
          <span class="drawer__spacer" />
          <el-button text size="small" @click="copyCurl">
            <el-icon style="margin-right: 4px"><CopyDocument /></el-icon>复制调用
          </el-button>
        </div>
        <el-alert v-if="task.blocked_reason" :title="`阻塞原因：${task.blocked_reason}`" type="error" :closable="false" show-icon class="drawer__alert" />
        <el-alert v-if="task.reject_reason" :title="`退回原因：${task.reject_reason}`" type="warning" :closable="false" show-icon class="drawer__alert" />
        <el-alert v-if="localError" :title="localError" type="error" :closable="false" show-icon class="drawer__alert" />
      </header>

      <div class="drawer__body">
        <section class="block">
          <div class="progress-head">
            <span class="block__title">交付进度</span>
            <b class="progress-num">{{ task.progress }}%</b>
          </div>
          <div class="progress-bar"><i :style="{ width: `${task.progress}%`, background: task.status_color }" /></div>
          <div class="progress-sub">
            <span>验收项 {{ task.subtask_done }}/{{ task.subtask_total }}</span>
            <span>·</span>
            <span>最近进展 {{ fmtShort(task.last_progress_at) }}</span>
            <span>·</span>
            <span>更新于 {{ fmtShort(task.updated_at) }}</span>
          </div>
        </section>

        <section class="block">
          <h3 class="block__title">任务信息</h3>
          <dl class="meta-grid">
            <div class="meta-item">
              <dt>类别</dt>
              <dd>
                <span class="drawer__cat drawer__cat--inline" :style="{ color: task.category_color, background: `${task.category_color}12`, borderColor: `${task.category_color}33` }">{{ task.category_label }}</span>
                <span class="cat-desc">{{ task.category_desc }}</span>
              </dd>
            </div>
            <div class="meta-item">
              <dt>负责人</dt>
              <dd>{{ task.assignee_name || "未指派" }} <span v-if="task.assignee" class="mono muted">({{ task.assignee }})</span></dd>
            </div>
            <div class="meta-item">
              <dt>验收人</dt>
              <dd>{{ task.reviewer_name || "未指派" }} <span v-if="task.reviewer" class="mono muted">({{ task.reviewer }})</span></dd>
            </div>
            <div class="meta-item">
              <dt>里程碑</dt>
              <dd>{{ detail.milestone?.name || "—" }} <span class="mono muted">({{ detail.milestone?.id }})</span></dd>
            </div>
            <div class="meta-item">
              <dt>优先级 / SLA</dt>
              <dd>{{ task.priority_label }} / {{ task.sla_hours ? `${task.sla_hours} 小时` : "未设定" }}</dd>
            </div>
            <div class="meta-item">
              <dt>开始时间</dt>
              <dd>{{ fmtDateTime(task.started_at) }}</dd>
            </div>
            <div class="meta-item">
              <dt>提交验收</dt>
              <dd>{{ fmtDateTime(task.submitted_at) }}</dd>
            </div>
            <div class="meta-item">
              <dt>验收通过</dt>
              <dd>{{ fmtDateTime(task.accepted_at) }}</dd>
            </div>
            <div class="meta-item">
              <dt>完成时间</dt>
              <dd>{{ fmtDateTime(task.done_at) }}</dd>
            </div>
            <div class="meta-item">
              <dt>基线提交</dt>
              <dd class="mono">{{ task.base_commit || "—" }}</dd>
            </div>
            <div class="meta-item">
              <dt>创建时间 / 创建人</dt>
              <dd>{{ fmtDateTime(task.created_at) }} · {{ task.created_by }}</dd>
            </div>
            <div v-if="task.tags.length" class="meta-item meta-item--full">
              <dt>标签</dt>
              <dd class="chips"><span v-for="tag in task.tags" :key="tag" class="chip-tag">{{ tag }}</span></dd>
            </div>
            <div v-if="task.write_scope.length" class="meta-item meta-item--full">
              <dt>写范围</dt>
              <dd class="chips"><span v-for="w in task.write_scope" :key="w" class="chip-scope mono">{{ w }}</span></dd>
            </div>
            <div v-if="task.refs.length" class="meta-item meta-item--full">
              <dt>引用</dt>
              <dd class="chips"><span v-for="r in task.refs" :key="r" class="chip-tag">{{ r }}</span></dd>
            </div>
            <div class="meta-item meta-item--full">
              <dt>用量</dt>
              <dd class="usage-row">
                <template v-if="usageRows.length">
                  <span v-for="u in usageRows" :key="u.key" class="usage-chip">
                    <span class="usage-chip__k">{{ u.label }}</span>
                    <b class="mono">{{ u.value }}</b>
                  </span>
                </template>
                <span v-else class="muted">未上报（未知，不补 0）</span>
                <span v-if="task.reap_count" class="muted usage-reaped">· 已被显式回收 {{ task.reap_count }} 次</span>
              </dd>
            </div>
          </dl>
        </section>

        <section v-if="task.description" class="block">
          <h3 class="block__title">说明</h3>
          <p class="desc">{{ task.description }}</p>
        </section>

        <section class="block">
          <div class="block__head">
            <h3 class="block__title">验收项 <span class="count">{{ task.subtask_done }}/{{ task.subtask_total }}</span></h3>
            <span class="block__hint">全部完成且每项都有证据，才能提交验收</span>
          </div>
          <div v-if="!detail.subtasks.length" class="empty-hint">尚未拆分验收项</div>
          <div v-else class="sub-list">
            <div v-for="sub in detail.subtasks" :key="sub.id" class="sub-item" :class="{ 'is-done': sub.done }">
              <div class="sub-item__main">
                <el-icon :size="16" class="sub-item__icon"><CircleCheckFilled v-if="sub.done" /><CircleCheck v-else /></el-icon>
                <div class="sub-item__text">
                  <div class="sub-item__line">
                    <span class="sub-item__id mono">{{ sub.id }}</span>
                    <span class="sub-item__title">{{ sub.title }}</span>
                  </div>
                  <div v-if="sub.evidence" class="sub-item__evidence"><b>证据</b> {{ sub.evidence }}</div>
                  <div v-else-if="sub.done" class="sub-item__evidence sub-item__evidence--missing"><b>证据</b> 缺失：补齐后才能提交验收</div>
                  <div v-if="sub.tests" class="sub-item__evidence">
                    <b>测试</b> <span class="mono">{{ sub.tests.cmd || "（未填命令）" }}</span> → 退出码 {{ sub.tests.exit_code ?? "—" }}
                  </div>
                  <div v-if="sub.done" class="sub-item__meta">由 <span class="mono">{{ sub.done_by }}</span> 完成 · {{ fmtShort(sub.done_at) }}</div>
                </div>
                <div class="sub-item__ops">
                  <el-button v-if="!sub.done && canCheckAc" size="small" text type="primary" @click="startComplete(sub)">完成</el-button>
                  <el-button v-if="sub.done && canEdit && ['started', 'blocked', 'rejected'].includes(task.status)" size="small" text @click="reopen(sub)">重开</el-button>
                  <el-button v-if="canManageAc" size="small" text type="danger" @click="removeSub(sub)">删除</el-button>
                </div>
              </div>
              <div v-if="completingId === sub.id" class="sub-item__editor sub-item__editor--col">
                <el-input v-model="evidenceInput" size="small" placeholder="证据（提交验收前必填）：file:line / 测试 id / 命令输出摘要" @keyup.enter="confirmComplete(sub)" />
                <div class="sub-item__tests">
                  <el-input v-model="testCmd" size="small" placeholder="验证命令（可选），如 pytest -q" />
                  <el-input v-model="testExit" size="small" placeholder="退出码（0 通过）" style="width: 132px" />
                </div>
                <div class="sub-item__editor-ops">
                  <el-button size="small" type="primary" :loading="busy" @click="confirmComplete(sub)">确认完成</el-button>
                  <el-button size="small" @click="completingId = ''">取消</el-button>
                  <span class="block__hint">退出码非 0 会被拒绝（失败不记账）</span>
                </div>
              </div>
            </div>
          </div>
          <div v-if="canManageAc" class="sub-add">
            <el-input v-model="newSubtaskTitle" size="small" placeholder="新增验收项：一句话、可二值判定" @keyup.enter="addSub" />
            <el-button size="small" @click="addSub">添加</el-button>
          </div>
        </section>

        <section v-if="!task.subtask_total && task.status === 'started' && canEdit" class="block">
          <h3 class="block__title">上报进度 <span class="block__hint">（该任务未配置验收项）</span></h3>
          <div class="progress-report">
            <el-input-number v-model="progressPercent" :min="0" :max="100" :step="5" size="small" style="width: 108px" />
            <el-input v-model="progressMsg" size="small" placeholder="进展说明（可选）" @keyup.enter="submitProgress" />
            <el-button size="small" type="primary" :loading="busy" @click="submitProgress">上报</el-button>
          </div>
          <div class="progress-report progress-report--usage">
            <el-input v-model="progressUsageIn" size="small" placeholder="input_tokens（可选）" style="width: 140px" />
            <el-input v-model="progressUsageOut" size="small" placeholder="output_tokens（可选）" style="width: 148px" />
            <span class="block__hint">用量：未知留空，不补 0</span>
          </div>
        </section>

        <section v-if="detail.depends_on.length || detail.dependents.length" class="block">
          <h3 class="block__title">依赖关系</h3>
          <div class="deps">
            <div v-if="detail.depends_on.length" class="deps__row">
              <span class="deps__label">前置任务</span>
              <button v-for="d in detail.depends_on" :key="d.id" class="dep-link" @click="openTask(d.id)">
                <span class="mono">{{ d.id }}</span>
                <span class="dep-link__title">{{ d.title }}</span>
                <span class="dep-link__status" :style="{ color: statusColor(d.status) }">{{ d.status_label }}</span>
              </button>
            </div>
            <div v-if="detail.dependents.length" class="deps__row">
              <span class="deps__label">被依赖</span>
              <button v-for="d in detail.dependents" :key="d.id" class="dep-link" @click="openTask(d.id)">
                <span class="mono">{{ d.id }}</span>
                <span class="dep-link__title">{{ d.title }}</span>
                <span class="dep-link__status" :style="{ color: statusColor(d.status) }">{{ d.status_label }}</span>
              </button>
            </div>
          </div>
        </section>

        <section v-if="handoffEvents.length" class="block">
          <div class="block__head">
            <h3 class="block__title">交接记录 <span class="count">{{ handoffEvents.length }}</span></h3>
            <span class="block__hint">控制权转移（task.handed_off）</span>
          </div>
          <div class="handoff-list">
            <div v-for="ev in handoffEvents" :key="ev.seq" class="handoff-item">
              <div class="handoff-item__head">
                <span class="handoff-item__flow"><b class="mono">{{ ev.data.from || "未指派" }}</b> → <b class="mono">{{ ev.data.to }}</b></span>
                <span v-if="ev.data.target_online === false" class="handoff-item__warn">接手人离线</span>
                <span class="handoff-item__meta"><span class="mono">{{ ev.actor }}</span> · {{ fmtShort(ev.ts) }} · #{{ ev.seq }}</span>
              </div>
              <div class="handoff-item__reason">{{ ev.data.reason }}<template v-if="ev.data.note">；{{ ev.data.note }}</template></div>
            </div>
          </div>
        </section>

        <section class="block">
          <div class="block__head">
            <h3 class="block__title">事件时间线</h3>
            <span class="block__hint">{{ detail.events.length }} 条</span>
          </div>
          <div class="timeline">
            <div v-for="ev in detail.events" :key="ev.seq" class="tl-item">
              <span class="tl-item__dot" :style="{ background: eventColor(ev) }" />
              <div class="tl-item__head">
                <span class="tl-item__type">{{ eventLabel(ev.type) }}</span>
                <span class="tl-item__actor mono">{{ ev.actor }}</span>
                <span class="tl-item__time" :title="ev.ts">{{ fmtShort(ev.ts) }}</span>
                <span class="tl-item__seq">#{{ ev.seq }}</span>
              </div>
              <div class="tl-item__msg">
                <span v-if="['task.transitioned', 'task.synced'].includes(ev.type) && ev.from_status && ev.to_status" class="tl-state">
                  {{ statusLabel(ev.from_status) }} → {{ statusLabel(ev.to_status) }}
                </span>
                {{ ev.message }}
              </div>
            </div>
          </div>
        </section>

        <section class="block">
          <h3 class="block__title">评论 / 裁定</h3>
          <div class="comment-box">
            <el-input
              v-model="commentText"
              type="textarea"
              :rows="2"
              :placeholder="commentKind === 'ruling' ? '裁定（Ruling）：决定了什么、为什么、错了的代价（事件类型 task.ruling）' : '补充说明、决定或问题（会记入时间线）'"
            />
            <div class="comment-box__foot">
              <span class="comment-kind">
                <el-radio-group v-model="commentKind" size="small">
                  <el-radio-button value="comment">评论</el-radio-button>
                  <el-radio-button value="ruling">裁定</el-radio-button>
                </el-radio-group>
                <span class="block__hint">以 <span class="mono">{{ store.identity.id }}</span> 身份发布</span>
              </span>
              <el-button size="small" type="primary" :loading="busy" @click="submitComment">{{ commentKind === "ruling" ? "发布裁定" : "发布评论" }}</el-button>
            </div>
          </div>
        </section>
      </div>
    </div>
    <div v-else class="drawer-empty">
      <el-icon class="is-loading" :size="18"><Loading /></el-icon>
      <span>加载任务详情…</span>
    </div>
  </el-drawer>

  <!-- A5：控制权转移（Handoff） -->
  <el-dialog v-model="handoffVisible" title="转交控制权（Handoff）" width="460px" append-to-body :close-on-click-modal="false">
    <div class="dialog-form">
      <div class="dialog-field">
        <label>接手执行体</label>
        <el-select v-model="handoffTo" filterable placeholder="选择接手人" style="width: 100%">
          <el-option
            v-for="a in handoffCandidates"
            :key="a.id"
            :value="a.id"
            :label="`${a.id} · ${a.name}（${a.role_label}${a.online ? ' · 在线' : ' · 离线'}）`"
          />
        </el-select>
      </div>
      <div class="dialog-field">
        <label>转交原因（必填）</label>
        <el-input v-model="handoffReason" placeholder="如：原负责人离线 / 领域更匹配" />
      </div>
      <div class="dialog-field">
        <label>交接说明（可选）</label>
        <el-input v-model="handoffNote" placeholder="从哪一步继续、注意事项" />
      </div>
      <div v-if="localError" class="dialog-error">{{ localError }}</div>
      <p class="dialog-hint">会写入一条 task.handed_off 事件（from → to、原因、目标是否在线）并在抽屉展示「交接记录」；接手人离线只告警（target_offline）、不阻止转交。</p>
    </div>
    <template #footer>
      <el-button size="small" @click="handoffVisible = false">取消</el-button>
      <el-button size="small" type="primary" :loading="busy" @click="confirmHandoff">确认转交</el-button>
    </template>
  </el-dialog>

  <!-- A7：显式回收（Reap） -->
  <el-dialog v-model="reapVisible" title="显式回收任务（Reap）" width="440px" append-to-body :close-on-click-modal="false">
    <div class="dialog-form">
      <div class="dialog-field">
        <label>回收原因（可选）</label>
        <el-input v-model="reapReason" placeholder="如：负责人离线超过 TTL，释放占卡" />
      </div>
      <el-checkbox v-model="reapForce">负责人仍在线也强制回收（默认仅允许回收离线负责人）</el-checkbox>
      <div v-if="localError" class="dialog-error">{{ localError }}</div>
      <p class="dialog-hint">回收会把任务退回「待开始」、清空负责人并记一条 task.reaped 事件（幂等：重复回收不重复记）；验收项与进度保留。风险清单里的 stale_agent / overdue 只做披露，不会自动回收。</p>
    </div>
    <template #footer>
      <el-button size="small" @click="reapVisible = false">取消</el-button>
      <el-button size="small" type="danger" :loading="busy" @click="confirmReap">确认回收</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.drawer {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.drawer__head {
  padding: 18px 22px 14px;
  border-bottom: 1px solid var(--tc-line-soft);
  position: relative;
  flex: none;
}

/* 顶部状态色细条 */
.drawer__head::before {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  top: 0;
  height: 3px;
  background: var(--st-color, var(--tc-primary));
  opacity: 0.9;
}

.drawer__crumb {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--tc-muted);
  padding-right: 34px;
  min-height: 20px;
}

.crumb-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.crumb-dot {
  width: 7px;
  height: 7px;
  border-radius: 2px;
}

.crumb-sep {
  color: var(--tc-faint);
}

.drawer__close {
  position: absolute;
  top: 14px;
  right: 16px;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  border: none;
  background: transparent;
  color: var(--tc-muted);
  cursor: pointer;
  display: grid;
  place-items: center;
}

.drawer__close:hover {
  background: #f1f4fa;
  color: var(--tc-ink);
}

.drawer__title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  flex-wrap: wrap;
}

.drawer__code {
  font-family: var(--tc-mono);
  font-size: 12px;
  font-weight: 700;
  color: var(--tc-primary);
  background: var(--tc-primary-soft);
  border-radius: 6px;
  padding: 2px 8px;
}

.drawer__source {
  font-size: 11px;
  color: var(--tc-faint);
  border: 1px dashed #cbd5e1;
  border-radius: 5px;
  padding: 0 6px;
  height: 20px;
  display: inline-flex;
  align-items: center;
}

.drawer__cat {
  font-size: 11px;
  font-weight: 600;
  border: 1px solid transparent;
  border-radius: 5px;
  padding: 0 7px;
  height: 20px;
  display: inline-flex;
  align-items: center;
  white-space: nowrap;
  flex: none;
}

.drawer__cat--inline {
  margin-right: 8px;
  vertical-align: middle;
}

.cat-desc {
  font-size: 11.5px;
  color: var(--tc-faint);
  line-height: 1.5;
}

.drawer__title {
  margin: 8px 0 12px;
  font-size: 18px;
  font-weight: 700;
  color: var(--tc-ink);
  line-height: 1.4;
  letter-spacing: 0.01em;
  padding-right: 8px;
}

.drawer__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.drawer__actions .el-button {
  margin-left: 0;
}

.drawer__spacer {
  flex: 1;
}

.drawer__no-action {
  font-size: 12px;
  color: var(--tc-faint);
}

.drawer__alert {
  margin-top: 10px;
}

.drawer__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 6px 22px 28px;
}

.block {
  padding: 16px 0 14px;
  border-bottom: 1px solid var(--tc-line-soft);
}

.block:last-child {
  border-bottom: none;
}

.block__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.block__title {
  margin: 0 0 8px;
  font-size: 13.5px;
  font-weight: 650;
  color: var(--tc-ink);
  display: flex;
  align-items: center;
  gap: 6px;
}

.block__head .block__title {
  margin-bottom: 8px;
}

.block__hint {
  font-size: 11.5px;
  color: var(--tc-faint);
  font-weight: 400;
}

.count {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6px;
  border-radius: 5px;
  background: #f1f4fa;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.progress-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.progress-head .block__title {
  margin: 0;
}

.progress-num {
  font-size: 18px;
  color: var(--tc-ink);
  font-variant-numeric: tabular-nums;
}

.progress-bar {
  height: 7px;
  border-radius: 999px;
  background: #e9edf4;
  overflow: hidden;
  margin-top: 8px;
}

.progress-bar i {
  display: block;
  height: 100%;
  border-radius: 999px;
  transition: width 0.35s ease;
}

.progress-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 7px;
  font-size: 11.5px;
  color: var(--tc-faint);
}

.meta-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 9px 18px;
  margin: 0;
}

.meta-item {
  min-width: 0;
}

.meta-item--full {
  grid-column: 1 / -1;
}

.meta-item dt {
  font-size: 11.5px;
  color: var(--tc-faint);
  margin-bottom: 1px;
}

.meta-item dd {
  margin: 0;
  font-size: 12.5px;
  color: var(--tc-text);
  word-break: break-word;
}

.muted {
  color: var(--tc-faint);
  font-size: 11.5px;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.chip-tag {
  display: inline-flex;
  align-items: center;
  height: 21px;
  padding: 0 7px;
  border-radius: 5px;
  background: #f1f4fa;
  color: #475569;
  font-size: 11.5px;
  font-weight: 500;
}

.chip-scope {
  display: inline-flex;
  align-items: center;
  min-height: 21px;
  padding: 1px 7px;
  border-radius: 5px;
  background: #f8fafc;
  border: 1px solid #e6ebf3;
  color: #334155;
  font-size: 11.5px;
  word-break: break-all;
}

.desc {
  margin: 0;
  font-size: 12.5px;
  color: #334155;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}

.sub-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sub-item {
  padding: 6px 0;
  border-bottom: 1px dashed #eef2f7;
}

.sub-item:last-child {
  border-bottom: none;
}

.sub-item__main {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.sub-item__icon {
  color: #cbd5e1;
  margin-top: 2px;
  flex: none;
}

.sub-item.is-done .sub-item__icon {
  color: #16a34a;
}

.sub-item__text {
  min-width: 0;
  flex: 1;
}

.sub-item__line {
  display: flex;
  align-items: baseline;
  gap: 7px;
  flex-wrap: wrap;
}

.sub-item__id {
  font-size: 11px;
  color: var(--tc-faint);
  flex: none;
}

.sub-item__title {
  font-size: 12.5px;
  color: var(--tc-text);
  line-height: 1.55;
  word-break: break-word;
}

.sub-item.is-done .sub-item__title {
  color: var(--tc-muted);
}

.sub-item__evidence {
  margin-top: 3px;
  font-size: 11.5px;
  color: #475569;
  background: #f8fafc;
  border: 1px solid #eef2f7;
  border-radius: 6px;
  padding: 3px 7px;
  line-height: 1.5;
  word-break: break-word;
}

.sub-item__evidence b {
  color: var(--tc-faint);
  font-weight: 600;
  margin-right: 4px;
}

.sub-item__meta {
  margin-top: 2px;
  font-size: 11px;
  color: var(--tc-faint);
}

.sub-item__ops {
  display: flex;
  gap: 2px;
  flex: none;
}

.sub-item__ops .el-button {
  margin-left: 0;
  padding: 2px 4px;
  height: auto;
}

.sub-item__editor {
  display: flex;
  gap: 6px;
  margin: 6px 0 2px 24px;
}

.sub-add {
  display: flex;
  gap: 6px;
  margin-top: 9px;
}

.progress-report {
  display: flex;
  gap: 6px;
  align-items: center;
}

.deps {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.deps__row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  flex-wrap: wrap;
}

.deps__label {
  flex: none;
  font-size: 11.5px;
  color: var(--tc-faint);
  padding-top: 4px;
  width: 52px;
}

.dep-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 3px 8px;
  border-radius: 6px;
  border: 1px solid #e6ebf3;
  background: #fafbfd;
  cursor: pointer;
  font: inherit;
  color: var(--tc-text);
}

.dep-link:hover {
  border-color: #c7d2fe;
  background: var(--tc-primary-soft);
}

.dep-link .mono {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--tc-primary);
  flex: none;
}

.dep-link__title {
  font-size: 11.5px;
  color: var(--tc-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 190px;
}

.dep-link__status {
  font-size: 11px;
  font-weight: 600;
  flex: none;
}

.timeline {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 2px;
}

.tl-item {
  position: relative;
  padding-left: 16px;
}

.tl-item::before {
  content: "";
  position: absolute;
  left: 3px;
  top: 11px;
  bottom: -12px;
  width: 1px;
  background: #e8edf5;
}

.tl-item:last-child::before {
  display: none;
}

.tl-item__dot {
  position: absolute;
  left: 0;
  top: 5px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  box-shadow: 0 0 0 2px #fff;
}

.tl-item__head {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.tl-item__type {
  font-size: 12px;
  font-weight: 650;
  color: var(--tc-ink);
}

.tl-item__actor {
  font-size: 11px;
  color: var(--tc-primary);
  background: var(--tc-primary-soft);
  border-radius: 4px;
  padding: 0 5px;
}

.tl-item__time,
.tl-item__seq {
  font-size: 11px;
  color: var(--tc-faint);
}

.tl-item__msg {
  margin-top: 2px;
  font-size: 12px;
  color: #475569;
  line-height: 1.55;
  word-break: break-word;
  white-space: pre-wrap;
}

.tl-state {
  display: inline-block;
  font-size: 11px;
  font-weight: 600;
  color: #475569;
  background: #f1f4fa;
  border-radius: 4px;
  padding: 0 5px;
  margin-right: 3px;
}

.comment-box__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 7px;
}

.drawer-empty {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--tc-faint);
  font-size: 13px;
}

/* 手机（≤ 768px）：全屏抽屉，增大触摸目标 */
@media (max-width: 768px) {
  .drawer__head {
    padding: 15px 16px 12px;
  }

  .drawer__crumb {
    padding-right: 40px;
    font-size: 11.5px;
  }

  .drawer__close {
    top: 10px;
    right: 8px;
    width: 38px;
    height: 38px;
  }

  .drawer__title {
    font-size: 17px;
    margin: 8px 0 10px;
    line-height: 1.45;
  }

  .drawer__actions {
    gap: 6px;
  }

  .drawer__actions .el-button {
    flex: 1 1 auto;
  }

  .drawer__spacer {
    display: none;
  }

  .drawer__body {
    padding: 2px 16px 32px;
  }

  .block {
    padding: 14px 0 12px;
  }

  .meta-grid {
    grid-template-columns: 1fr 1fr;
    gap: 10px 14px;
  }

  .sub-item {
    padding: 9px 0;
  }

  .sub-item__main {
    flex-wrap: wrap;
  }

  .sub-item__ops {
    width: 100%;
    justify-content: flex-end;
    margin-top: 2px;
  }

  .sub-item__ops .el-button {
    height: 30px;
    padding: 2px 10px;
    font-size: 12.5px;
  }

  .sub-item__editor {
    margin: 8px 0 2px;
    flex-wrap: wrap;
  }

  .sub-item__editor .el-input {
    flex: 1 1 100%;
  }

  .sub-add {
    margin-top: 10px;
  }

  .progress-report {
    flex-wrap: wrap;
  }

  .progress-report .el-input {
    flex: 1 1 130px;
  }

  .dep-link__title {
    max-width: 150px;
  }

  .comment-box__foot {
    gap: 8px;
  }
}

@media (max-width: 420px) {
  .meta-grid {
    grid-template-columns: 1fr;
  }
}

/* ---------- A3 / A5 / A7 / B3 新增：证据缺失、测试证据、用量、交接记录、弹窗 ---------- */
.sub-item__evidence--missing {
  color: #b45309;
  background: #fffbeb;
  border-color: #fde68a;
}

.sub-item__editor--col {
  flex-direction: column;
  align-items: stretch;
}

.sub-item__tests {
  display: flex;
  gap: 6px;
}

.sub-item__editor-ops {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.progress-report--usage {
  margin-top: 6px;
  flex-wrap: wrap;
}

.usage-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.usage-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 1px 7px;
  border-radius: 999px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  font-size: 11.5px;
}

.usage-chip__k {
  color: var(--tc-faint);
}

.usage-reaped {
  font-size: 11.5px;
}

.handoff-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.handoff-item {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 7px 10px;
  background: #f8fafc;
}

.handoff-item__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
}

.handoff-item__flow b {
  color: var(--tc-primary);
}

.handoff-item__warn {
  font-size: 11px;
  font-weight: 600;
  color: #b45309;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 4px;
  padding: 0 5px;
}

.handoff-item__meta {
  margin-left: auto;
  font-size: 11px;
  color: var(--tc-faint);
}

.handoff-item__reason {
  margin-top: 3px;
  font-size: 12px;
  color: #475569;
  line-height: 1.5;
  word-break: break-word;
}

.comment-kind {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dialog-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dialog-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.dialog-field label {
  font-size: 12px;
  color: var(--tc-muted);
}

.dialog-error {
  font-size: 12px;
  color: #dc2626;
}

.dialog-hint {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--tc-faint);
  line-height: 1.6;
}

@media (max-width: 768px) {
  .sub-item__tests {
    flex-wrap: wrap;
  }

  .sub-item__tests .el-input {
    flex: 1 1 100%;
    width: auto !important;
  }

  .progress-report--usage .el-input {
    flex: 1 1 130px;
    width: auto !important;
  }
}
</style>
