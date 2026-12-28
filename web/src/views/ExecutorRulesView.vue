<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { CopyDocument, DocumentChecked, Monitor, Refresh, SetUp } from "@element-plus/icons-vue";
import { api, ApiError } from "../api";
import { useTaskStore } from "../stores/task";
import type { ExecutorMachine, ExecutorPromptPreview, ExecutorPromptWriteResult, ExecutorSlot, ExecutorsResponse } from "../types";

type Sel = { type: "machine" | "slot"; id: string };

const store = useTaskStore();
const data = ref<ExecutorsResponse | null>(null);
const selected = ref<Sel>({ type: "slot", id: "W1" });
const loading = ref(false);
const savingMachine = ref(false);
const savingSlot = ref(false);
const savingGlobal = ref(false);
const writing = ref(false);

const machineDraft = reactive<Record<string, string>>({});
const slotDraft = reactive<Record<string, string>>({});
const globalDraft = ref("");

const preview = ref<ExecutorPromptPreview | null>(null);
const promptText = ref("");
const writeWarning = ref("");
const lastWriteInfo = ref<ExecutorPromptWriteResult | null>(null);
const scheduleText = ref("");
const scheduleWarning = ref("");
const lastScheduleWrite = ref<ExecutorPromptWriteResult | null>(null);

const MACHINE_KEYS = [
  "code", "name", "role", "os", "python_path", "repo_path", "shared_dir", "drive_map",
  "ssh_access", "public_net", "github_use", "scheduler_note", "notes",
] as const;
const SLOT_KEYS = [
  "agent_id", "name", "machine_id", "kind", "scheduler", "trigger_text", "title",
  "duties", "traits", "prompt_source", "prompt_file",
  "trigger_minutes", "rrule", "schedule_state", "task_count",
] as const;

const machines = computed<ExecutorMachine[]>(() => data.value?.machines ?? []);
const slots = computed<ExecutorSlot[]>(() => data.value?.slots ?? []);
const canEdit = computed(() => store.identity.role === "owner");
const runtimeOk = computed(() => !!data.value?.runtime.available);
const currentMachine = computed(() => machines.value.find((m) => m.id === selected.value.id) || null);
const currentSlot = computed(() => slots.value.find((s) => s.id === selected.value.id) || null);
const machineSlots = computed(() => slots.value.filter((s) => s.machine_id === selected.value.id));
const hasUnsavedPrompt = computed(() => promptText.value.trim() !== (preview.value?.managed_prompt || "").trim());
const hasUnsavedSchedule = computed(() => scheduleText.value.trim() !== (preview.value?.managed_schedule_prompt || "").trim());

function errText(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : String(e);
}

function isSel(type: Sel["type"], id: string): boolean {
  return selected.value.type === type && selected.value.id === id;
}

function fillDraft(target: Record<string, string>, source: Record<string, unknown> | ExecutorMachine | ExecutorSlot | null, keys: readonly string[]): void {
  for (const k of keys) {
    const v = source ? (source as Record<string, unknown>)[k] : "";
    target[k] = v == null ? "" : String(v);
  }
}

async function loadPreview(): Promise<void> {
  if (selected.value.type !== "slot") return;
  try {
    const pv = await api.fetchExecutorPrompt(selected.value.id);
    preview.value = pv;
    promptText.value = pv.text;
    scheduleText.value = pv.schedule_text;
    writeWarning.value = "";
    scheduleWarning.value = "";
    lastWriteInfo.value = null;
    lastScheduleWrite.value = null;
  } catch (e) {
    preview.value = null;
    promptText.value = "";
    scheduleText.value = "";
    ElMessage.error(errText(e));
  }
}

async function loadAll(opts: { resetGlobal?: boolean; resetDraft?: boolean; keepPrompt?: boolean } = {}): Promise<void> {
  loading.value = true;
  try {
    const res = await api.fetchExecutors();
    data.value = res;
    if (opts.resetGlobal !== false) globalDraft.value = res.global.rules;
    if (selected.value.type === "slot") {
      const s = res.slots.find((x) => x.id === selected.value.id) || res.slots[0];
      if (s) {
        selected.value = { type: "slot", id: s.id };
        if (opts.resetDraft !== false) fillDraft(slotDraft, s, SLOT_KEYS);
        if (!opts.keepPrompt) await loadPreview();
      }
    } else {
      const m = res.machines.find((x) => x.id === selected.value.id) || res.machines[0];
      if (m) {
        selected.value = { type: "machine", id: m.id };
        fillDraft(machineDraft, m, MACHINE_KEYS);
      }
    }
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    loading.value = false;
  }
}

function selectMachine(id: string): void {
  selected.value = { type: "machine", id };
  const m = machines.value.find((x) => x.id === id) || null;
  fillDraft(machineDraft, m, MACHINE_KEYS);
  preview.value = null;
  promptText.value = "";
  scheduleText.value = "";
}

function selectSlot(id: string): void {
  selected.value = { type: "slot", id };
  const s = slots.value.find((x) => x.id === id) || null;
  fillDraft(slotDraft, s, SLOT_KEYS);
  promptText.value = "";
  scheduleText.value = "";
  preview.value = null;
  void loadPreview();
}

async function saveMachine(): Promise<void> {
  if (!currentMachine.value || !canEdit.value) return;
  savingMachine.value = true;
  try {
    await api.updateExecutorMachine(store.identity.id, currentMachine.value.id, { ...machineDraft });
    ElMessage.success(`机器 ${currentMachine.value.id} 设定已保存`);
    await loadAll({ resetGlobal: false, resetDraft: true, keepPrompt: true });
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    savingMachine.value = false;
  }
}

async function saveSlot(): Promise<void> {
  if (!currentSlot.value || !canEdit.value) return;
  savingSlot.value = true;
  try {
    await api.updateExecutorSlot(store.identity.id, currentSlot.value.id, {
      ...slotDraft,
      task_count: Number(slotDraft.task_count || 0),
    });
    ElMessage.success(`槽位 ${currentSlot.value.id} 设定已保存，提示词已重新生成`);
    await loadAll({ resetGlobal: false, resetDraft: true });
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    savingSlot.value = false;
  }
}

async function saveGlobal(): Promise<void> {
  if (!canEdit.value) return;
  savingGlobal.value = true;
  try {
    await api.updateExecutorGlobal(store.identity.id, globalDraft.value);
    ElMessage.success("全局红线已保存；已写入托管的槽位需重新生成并写入");
    await loadAll({ resetGlobal: true, resetDraft: false, keepPrompt: true });
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    savingGlobal.value = false;
  }
}

function regeneratePrompt(): void {
  if (!preview.value) return;
  promptText.value = preview.value.text;
  writeWarning.value = "";
  ElMessage.success("已按当前设定重新生成（尚未写入托管）");
}

async function copyPrompt(): Promise<void> {
  try {
    await navigator.clipboard.writeText(promptText.value);
    ElMessage.success("提示词已复制");
  } catch {
    ElMessage.warning("浏览器不允许剪贴板访问，请手动全选复制");
  }
}

async function writePrompt(): Promise<void> {
  if (!currentSlot.value || !canEdit.value) return;
  writing.value = true;
  writeWarning.value = "";
  try {
    const res = await api.writeExecutorPrompt(store.identity.id, currentSlot.value.id, promptText.value, "prompt");
    lastWriteInfo.value = res;
    writeWarning.value = res.warning || "";
    if (res.file_written) ElMessage.success(`已写入托管提示词：${res.prompt_file}`);
    else ElMessage.warning(res.warning || "已保存到数据库，但文件未写入");
    const res2 = await api.fetchExecutors();
    data.value = res2;
    const pv = await api.fetchExecutorPrompt(currentSlot.value.id);
    preview.value = pv;
    promptText.value = res.text;
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    writing.value = false;
  }
}

function regenerateSchedule(): void {
  if (!preview.value) return;
  scheduleText.value = preview.value.schedule_text;
  scheduleWarning.value = "";
  ElMessage.success("已按当前设定重新生成定时任务提示词（尚未写入托管）");
}

async function copySchedule(): Promise<void> {
  try {
    await navigator.clipboard.writeText(scheduleText.value);
    ElMessage.success("定时任务提示词已复制");
  } catch {
    ElMessage.warning("浏览器不允许剪贴板访问，请手动全选复制");
  }
}

async function writeSchedulePrompt(): Promise<void> {
  if (!currentSlot.value || !canEdit.value) return;
  writing.value = true;
  scheduleWarning.value = "";
  try {
    const res = await api.writeExecutorPrompt(store.identity.id, currentSlot.value.id, scheduleText.value, "schedule");
    lastScheduleWrite.value = res;
    scheduleWarning.value = res.warning || "";
    if (res.file_written) ElMessage.success(`已写入定时任务提示词：${res.prompt_file}`);
    else ElMessage.warning(res.warning || "已保存到数据库，但文件未写入");
    const res2 = await api.fetchExecutors();
    data.value = res2;
    const pv = await api.fetchExecutorPrompt(currentSlot.value.id);
    preview.value = pv;
    scheduleText.value = res.text;
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    writing.value = false;
  }
}

onMounted(() => {
  void loadAll({ resetGlobal: true });
});
</script>

<template>
  <div class="exec-view">
    <div class="page-head">
      <div>
        <h1 class="page-head__title">执行体规则管理</h1>
        <p class="page-head__desc">
          管理 3 台机器（TTT 本机 / 移动云电脑 / 腾讯云 tccloud）与 9 个槽位（W1~W3、M1~M6）的职责、路径、共享目录、盘符映射、SSH / 外网 / GitHub 设定；
          按设定生成每个执行体的提示词，并可一键写入托管（数据库 + <code>_runtime/plan/executor-prompts/&lt;槽位&gt;.md</code> + 规则快照）。
        </p>
      </div>
      <div class="head-stats">
        <span class="head-pill" :class="runtimeOk ? 'is-ok' : 'is-warn'">
          <i /> {{ runtimeOk ? "托管写入可用" : "托管文件不可用（仅存库）" }}
        </span>
        <span class="head-pill">当前身份 <b class="mono">{{ store.identity.id }}</b> · {{ canEdit ? "可编辑" : "只读" }}</span>
        <el-button size="small" :loading="loading" @click="loadAll({ resetGlobal: true })">
          <el-icon style="margin-right: 4px"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="!canEdit"
      class="exec-alert"
      type="info"
      :closable="false"
      show-icon
      title="当前身份无编辑权限：仅主控 / Owner（W1 或 owner）可保存设定与写入提示词，其余身份只读。"
    />
    <el-alert
      v-if="data && !runtimeOk"
      class="exec-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="`未检测到可写的运行态目录（${data.runtime.dir || '未配置'}）：写入托管提示词只会保存到数据库；在 TTT 本机（L 盘）运行时才会落地文件。`"
    />

    <div class="exec-layout">
      <aside class="side tc-card">
        <div class="side__group">
          <div class="side__title"><el-icon><Monitor /></el-icon>机器 · {{ machines.length }}</div>
          <button
            v-for="m in machines"
            :key="m.id"
            class="side-item"
            :class="{ 'is-active': isSel('machine', m.id) }"
            type="button"
            @click="selectMachine(m.id)"
          >
            <span class="side-item__badge mono">{{ m.id }}</span>
            <span class="side-item__main">
              <b>{{ m.name }}</b>
              <small>{{ m.role }}</small>
            </span>
          </button>
        </div>

        <div class="side__group">
          <div class="side__title"><el-icon><SetUp /></el-icon>槽位 · {{ slots.length }}（W1~W3 / M1~M6）</div>
          <button
            v-for="s in slots"
            :key="s.id"
            class="side-item"
            :class="{ 'is-active': isSel('slot', s.id) }"
            type="button"
            @click="selectSlot(s.id)"
          >
            <span class="side-item__badge mono">{{ s.id }}</span>
            <span class="side-item__main">
              <b>{{ s.name }}</b>
              <small>{{ s.machine_id }} · {{ s.trigger_text || s.scheduler }}</small>
            </span>
            <span v-if="s.prompt_dirty" class="side-item__dot" title="提示词设定有变更尚未写入托管" />
          </button>
        </div>
      </aside>

      <section class="main-col">
        <!-- 机器设定 -->
        <div v-if="selected.type === 'machine' && currentMachine" class="tc-card panel">
          <div class="panel__head">
            <div>
              <h3 class="card-title"><el-icon><Monitor /></el-icon>机器设定 · <span class="mono">{{ currentMachine.id }}</span> · {{ currentMachine.name }}</h3>
              <p class="panel__sub">机器级固定设定：路径、共享目录、盘符映射、访问通道与 GitHub 用法；该机器下 {{ machineSlots.length }} 个槽位共用。</p>
            </div>
            <el-button type="primary" size="small" :disabled="!canEdit" :loading="savingMachine" @click="saveMachine">
              <el-icon style="margin-right: 4px"><DocumentChecked /></el-icon>保存机器设定
            </el-button>
          </div>

          <el-form label-position="top" class="form-grid" @submit.prevent>
            <el-form-item label="机器代号 code"><el-input v-model="machineDraft.code" placeholder="TTT002 / tccloud" /></el-form-item>
            <el-form-item label="显示名 name"><el-input v-model="machineDraft.name" /></el-form-item>
            <el-form-item label="职责定位 role" class="span-2"><el-input v-model="machineDraft.role" /></el-form-item>
            <el-form-item label="操作系统 os" class="span-2"><el-input v-model="machineDraft.os" /></el-form-item>
            <el-form-item label="仓库根 repo_path" class="span-2">
              <el-input v-model="machineDraft.repo_path" class="mono" placeholder="L:/githubworkspace/云匠矩阵-V2.0" />
            </el-form-item>
            <el-form-item label="Python 解释器 python_path" class="span-2">
              <el-input v-model="machineDraft.python_path" class="mono" />
            </el-form-item>
            <el-form-item label="共享目录 shared_dir" class="span-2"><el-input v-model="machineDraft.shared_dir" /></el-form-item>
            <el-form-item label="盘符映射 drive_map" class="span-2"><el-input v-model="machineDraft.drive_map" /></el-form-item>
            <el-form-item label="SSH 通道 ssh_access" class="span-2">
              <el-input v-model="machineDraft.ssh_access" type="textarea" :autosize="{ minRows: 2, maxRows: 5 }" />
            </el-form-item>
            <el-form-item label="外网访问 public_net" class="span-2">
              <el-input v-model="machineDraft.public_net" type="textarea" :autosize="{ minRows: 2, maxRows: 5 }" />
            </el-form-item>
            <el-form-item label="GitHub 利用 github_use" class="span-2">
              <el-input v-model="machineDraft.github_use" type="textarea" :autosize="{ minRows: 2, maxRows: 5 }" />
            </el-form-item>
            <el-form-item label="调度概况 scheduler_note" class="span-2"><el-input v-model="machineDraft.scheduler_note" /></el-form-item>
            <el-form-item label="备注 notes" class="span-2">
              <el-input v-model="machineDraft.notes" type="textarea" :autosize="{ minRows: 2, maxRows: 5 }" />
            </el-form-item>
          </el-form>
          <div class="meta-line">
            最近更新：{{ currentMachine.updated_at || "—" }} · {{ currentMachine.updated_by || "—" }} ·
            该机器槽位：<span class="mono">{{ machineSlots.map((s) => s.id).join(" / ") || "—" }}</span>
          </div>
        </div>

        <!-- 槽位设定 + 提示词 -->
        <template v-if="selected.type === 'slot' && currentSlot">
          <div class="tc-card panel">
            <div class="panel__head">
              <div>
                <h3 class="card-title"><el-icon><SetUp /></el-icon>槽位设定 · <span class="mono">{{ currentSlot.id }}</span> · {{ currentSlot.name }}</h3>
                <p class="panel__sub">槽位级设定：归属机器、调度节拍、职责与边界、流程源文件与托管提示词路径；保存后自动重新生成提示词预览。</p>
              </div>
              <el-button type="primary" size="small" :disabled="!canEdit" :loading="savingSlot" @click="saveSlot">
                <el-icon style="margin-right: 4px"><DocumentChecked /></el-icon>保存槽位设定
              </el-button>
            </div>

            <el-form label-position="top" class="form-grid" @submit.prevent>
              <el-form-item label="显示名 name"><el-input v-model="slotDraft.name" /></el-form-item>
              <el-form-item label="执行体 ID agent_id"><el-input v-model="slotDraft.agent_id" class="mono" placeholder="W1 / mavis-1" /></el-form-item>
              <el-form-item label="归属机器 machine_id">
                <el-select v-model="slotDraft.machine_id" style="width: 100%">
                  <el-option v-for="m in machines" :key="m.id" :value="m.id" :label="`${m.id} · ${m.name}`" />
                </el-select>
              </el-form-item>
              <el-form-item label="调度类型 kind">
                <el-select v-model="slotDraft.kind" style="width: 100%">
                  <el-option v-for="k in data?.meta.kinds || []" :key="k.value" :value="k.value" :label="k.label" />
                </el-select>
              </el-form-item>
              <el-form-item label="角色定位 title" class="span-2"><el-input v-model="slotDraft.title" /></el-form-item>
              <el-form-item label="调度器 scheduler"><el-input v-model="slotDraft.scheduler" /></el-form-item>
              <el-form-item label="触发节拍 trigger_text"><el-input v-model="slotDraft.trigger_text" placeholder=":06 / :20 / :40 / :58" /></el-form-item>
              <el-form-item label="职责 duties" class="span-2">
                <el-input v-model="slotDraft.duties" type="textarea" :autosize="{ minRows: 3, maxRows: 8 }" />
              </el-form-item>
              <el-form-item label="特点与边界 traits" class="span-2">
                <el-input v-model="slotDraft.traits" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" />
              </el-form-item>
              <el-form-item label="流程源文件 prompt_source">
                <el-input v-model="slotDraft.prompt_source" class="mono" placeholder="_runtime/plan/W1-值守巡检.md" />
              </el-form-item>
              <el-form-item label="托管提示词文件 prompt_file">
                <el-input v-model="slotDraft.prompt_file" class="mono" placeholder="_runtime/plan/executor-prompts/W1.md" />
              </el-form-item>
              <el-form-item label="触发分 trigger_minutes（逗号分隔）">
                <el-input v-model="slotDraft.trigger_minutes" class="mono" placeholder="6,20,40,58" />
              </el-form-item>
              <el-form-item label="任务数 task_count">
                <el-input v-model="slotDraft.task_count" class="mono" placeholder="4（WorkBuddy 四档 / 马维斯 2 / W3 为 0）" />
              </el-form-item>
              <el-form-item label="rrule / cron">
                <el-input v-model="slotDraft.rrule" class="mono" placeholder="FREQ=HOURLY;INTERVAL=1" />
              </el-form-item>
              <el-form-item label="调度状态 schedule_state">
                <el-input v-model="slotDraft.schedule_state" placeholder="已建（4 档）/ 待建（4 档）/ 无定时（事件驱动）" />
              </el-form-item>
            </el-form>
            <div class="meta-line">
              最近更新：{{ currentSlot.updated_at || "—" }} · {{ currentSlot.updated_by || "—" }} ·
              机器：{{ currentSlot.machine_name }}（{{ currentSlot.machine_id }}）
            </div>
          </div>

          <div class="tc-card panel prompt-panel">
            <div class="panel__head">
              <div>
                <h3 class="card-title"><el-icon><DocumentChecked /></el-icon>生成的提示词 · <span class="mono">{{ currentSlot.id }}</span></h3>
                <p class="panel__sub">由「机器设定 + 槽位设定 + 全局红线」实时合成；可直接修改文本后写入托管，或重新生成覆盖。</p>
              </div>
              <div class="prompt-actions">
                <el-tag v-if="hasUnsavedPrompt" type="warning" size="small" effect="plain">有未写入托管的修改</el-tag>
                <el-tag v-else-if="preview?.managed_prompt" type="success" size="small" effect="plain">已与托管版本一致</el-tag>
                <el-tag v-else type="info" size="small" effect="plain">尚未写入托管</el-tag>
                <el-button size="small" :disabled="!preview" @click="regeneratePrompt">重新生成</el-button>
                <el-button size="small" :disabled="!promptText" @click="copyPrompt">
                  <el-icon style="margin-right: 4px"><CopyDocument /></el-icon>复制
                </el-button>
                <el-button type="primary" size="small" :disabled="!canEdit" :loading="writing" @click="writePrompt">
                  写入托管提示词
                </el-button>
              </div>
            </div>

            <el-alert
              v-if="writeWarning"
              class="exec-alert"
              type="warning"
              :closable="false"
              show-icon
              :title="writeWarning"
            />
            <textarea v-model="promptText" class="prompt-editor mono" spellcheck="false" aria-label="槽位提示词" />

            <div class="prompt-meta">
              <span>托管文件：<code>{{ preview?.prompt_file || slotDraft.prompt_file || "—" }}</code></span>
              <span :class="preview?.file_exists ? 'ok' : 'warn'">{{ preview?.file_exists ? "磁盘文件已存在" : "磁盘文件尚未生成" }}</span>
              <span v-if="lastWriteInfo">
                最近写入：{{ lastWriteInfo.updated_at }} · {{ lastWriteInfo.updated_by }} ·
                {{ lastWriteInfo.file_written ? "已落盘" : "仅存库" }}
              </span>
              <span v-else-if="preview?.updated_at">托管更新：{{ preview.updated_at }} · {{ preview.updated_by }}</span>
              <span v-if="preview?.prompt_path">路径：<code>{{ preview.prompt_path }}</code></span>
            </div>
            <p class="panel__foot">
              写入内容：保存到任务中心数据库（executor_slots.managed_prompt）→ 写 <code>_runtime/plan/executor-prompts/&lt;槽位&gt;.md</code> → 刷新 <code>_runtime/plan/executor-rules.json</code> 快照。
              不覆盖 W1/W2 的巡检 SOP 与马维斯的自包含块；如需让调度器直接引用生成结果，把调度器短句指向对应托管文件即可。
            </p>
          </div>

          <div class="tc-card panel prompt-panel">
            <div class="panel__head">
              <div>
                <h3 class="card-title"><el-icon><DocumentChecked /></el-icon>建立定时任务的提示词 · <span class="mono">{{ currentSlot.id }}</span></h3>
                <p class="panel__sub">按机器与槽位设定合成「如何在调度器里建定时任务」的整段提示词（WorkBuddy 四档 / 马维斯 A·B / W3 事件驱动），可复制或写入托管文件。</p>
              </div>
              <div class="prompt-actions">
                <el-tag v-if="hasUnsavedSchedule" type="warning" size="small" effect="plain">有未写入托管的修改</el-tag>
                <el-tag v-else-if="preview?.managed_schedule_prompt" type="success" size="small" effect="plain">已与托管版本一致</el-tag>
                <el-tag v-else type="info" size="small" effect="plain">尚未写入托管</el-tag>
                <el-button size="small" :disabled="!preview" @click="regenerateSchedule">重新生成</el-button>
                <el-button size="small" :disabled="!scheduleText" @click="copySchedule">
                  <el-icon style="margin-right: 4px"><CopyDocument /></el-icon>复制
                </el-button>
                <el-button type="primary" size="small" :disabled="!canEdit" :loading="writing" @click="writeSchedulePrompt">
                  写入定时任务提示词
                </el-button>
              </div>
            </div>
            <el-alert v-if="scheduleWarning" class="exec-alert" type="warning" :closable="false" show-icon :title="scheduleWarning" />
            <textarea v-model="scheduleText" class="prompt-editor prompt-editor--schedule mono" spellcheck="false" aria-label="建立定时任务的提示词" />
            <div class="prompt-meta">
              <span>托管文件：<code>{{ preview?.schedule_file || currentSlot.schedule_file || "—" }}</code></span>
              <span :class="preview?.schedule_file_exists ? 'ok' : 'warn'">{{ preview?.schedule_file_exists ? "磁盘文件已存在" : "磁盘文件尚未生成" }}</span>
              <span v-if="lastScheduleWrite">最近写入：{{ lastScheduleWrite.updated_at }} · {{ lastScheduleWrite.updated_by }} · {{ lastScheduleWrite.file_written ? "已落盘" : "仅存库" }}</span>
              <span>调度：{{ currentSlot.scheduler || "—" }} · 触发分 {{ currentSlot.trigger_minutes || "—" }} · 任务数 {{ currentSlot.task_count }} · {{ currentSlot.schedule_state || "未登记" }}</span>
            </div>
            <p class="panel__foot">
              内容随「机器（工位/路径/权限）+ 槽位（调度器/触发分/任务数/调度状态/流程源文件）」实时生成；写入后落 <code>&lt;槽位&gt;-schedule.md</code>。
              提示词内已写入实测引擎行为（hourly 忽略 BYMINUTE、validFrom 错峰、马维斯自包含块逐字粘贴、W3 事件驱动不建定时），照做即可建出可用定时。
            </p>
          </div>
        </template>

        <!-- 全局红线 -->
        <div class="tc-card panel">
          <div class="panel__head">
            <div>
              <h3 class="card-title"><el-icon><DocumentChecked /></el-icon>全局红线（注入所有槽位提示词）</h3>
              <p class="panel__sub">所有槽位提示词第 4 节均引用此文本；修改后各槽位需重新生成并写入托管。</p>
            </div>
            <el-button size="small" type="primary" plain :disabled="!canEdit" :loading="savingGlobal" @click="saveGlobal">保存全局红线</el-button>
          </div>
          <textarea v-model="globalDraft" class="prompt-editor prompt-editor--short mono" spellcheck="false" aria-label="全局红线" />
          <div class="meta-line">
            最近更新：{{ data?.global.updated_at || "—" }} · {{ data?.global.updated_by || "—" }} · 快照：{{ data?.generated_at || "—" }} ·
            运行态目录：<code>{{ data?.runtime.dir || "—" }}</code>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.exec-view {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.head-stats {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.head-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border-radius: 999px;
  background: #fff;
  border: 1px solid var(--tc-line);
  font-size: 12px;
  color: var(--tc-muted);
  white-space: nowrap;
}

.head-pill.is-ok {
  color: #15803d;
  background: #ecfdf3;
  border-color: #bbf7d0;
}

.head-pill.is-warn {
  color: #b45309;
  background: #fffbeb;
  border-color: #fde68a;
}

.head-pill i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}

.exec-alert {
  margin-bottom: 2px;
}

.exec-layout {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.side {
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  position: sticky;
  top: 10px;
}

.side__group {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.side__title {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 500;
  color: var(--tc-muted);
  padding: 4px 6px;
}

.side-item {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 8px 9px;
  border: 1px solid transparent;
  border-radius: 10px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: var(--tc-text);
  font: inherit;
}

.side-item:hover {
  background: #f5f7fc;
}

.side-item.is-active {
  background: var(--tc-primary-soft);
  border-color: #c7d2fe;
}

.side-item__badge {
  flex: 0 0 auto;
  min-width: 44px;
  padding: 3px 6px;
  border-radius: 7px;
  background: #eef2ff;
  color: var(--tc-primary);
  font-size: 12px;
  text-align: center;
}

.side-item__main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1;
}

.side-item__main b {
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.side-item__main small {
  font-size: 11px;
  color: var(--tc-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.side-item__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #d97706;
  flex: 0 0 auto;
}

.main-col {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.panel {
  padding: 16px;
}

.panel__head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.panel__head .card-title {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
}

.panel__sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--tc-muted);
  line-height: 1.6;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 2px 16px;
}

.form-grid .span-2 {
  grid-column: 1 / -1;
}

.form-grid :deep(.el-form-item) {
  margin-bottom: 12px;
}

.form-grid :deep(.el-form-item__label) {
  font-size: 12px;
  color: var(--tc-muted);
  padding-bottom: 4px;
  line-height: 1.4;
}

.meta-line {
  margin-top: 6px;
  padding-top: 10px;
  border-top: 1px dashed var(--tc-line);
  font-size: 12px;
  color: var(--tc-muted);
  line-height: 1.7;
  word-break: break-all;
}

.meta-line code,
.panel__foot code {
  font-family: var(--tc-mono);
  font-size: 11.5px;
  background: #f1f5f9;
  padding: 1px 5px;
  border-radius: 4px;
}

.prompt-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.prompt-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.prompt-editor {
  width: 100%;
  min-height: 460px;
  resize: vertical;
  padding: 12px 14px;
  border: 1px solid var(--tc-line);
  border-radius: 10px;
  background: #fbfcff;
  color: var(--tc-ink);
  font-family: var(--tc-mono);
  font-size: 12.5px;
  line-height: 1.7;
  box-sizing: border-box;
  outline: none;
}

.prompt-editor:focus {
  border-color: #a5b4fc;
  box-shadow: 0 0 0 3px rgba(52, 81, 178, 0.1);
}

.prompt-editor--short {
  min-height: 140px;
}

.prompt-editor--schedule {
  min-height: 320px;
}

.prompt-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--tc-muted);
}

.prompt-meta .ok {
  color: #15803d;
}

.prompt-meta .warn {
  color: #b45309;
}

.panel__foot {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--tc-faint);
  line-height: 1.7;
}

@media (max-width: 980px) {
  .exec-layout {
    grid-template-columns: 1fr;
  }

  .side {
    position: static;
  }

  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
