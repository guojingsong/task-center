<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Refresh, VideoPlay } from "@element-plus/icons-vue";
import { api, ApiError } from "../api";
import { useTaskStore } from "../stores/task";
import type { MarvisTimerItem, MarvisTimersResponse, TimerItem, TimersResponse, TriggerPreset, TriggerPresetsResponse, TriggerRecentItem, TriggerResult } from "../types";

const store = useTaskStore();
const info = ref<TriggerPresetsResponse | null>(null);
const recent = ref<TriggerRecentItem[]>([]);
const loading = ref(false);
const running = ref("");
const target = ref("wb");
const text = ref("");
const last = ref<TriggerResult | null>(null);
const timers = ref<TimersResponse | null>(null);
const timerBusy = ref("");
const mtimers = ref<MarvisTimersResponse | null>(null);
const mtimerBusy = ref("");
let timer: number | null = null;

const canEdit = computed(() => store.identity.role === "owner");
const presets = computed<TriggerPreset[]>(() => info.value?.presets || []);
const targets = computed(() => info.value?.targets || []);
const upstreamOk = computed(() => !!info.value?.available);
const timerList = computed<TimerItem[]>(() => timers.value?.timers || []);
const mtimerList = computed<MarvisTimerItem[]>(() => mtimers.value?.timers || []);

function errText(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : String(e);
}

async function load(reloadInfo = false): Promise<void> {
  loading.value = true;
  try {
    if (reloadInfo || !info.value) info.value = await api.fetchTriggerPresets();
    const r = await api.fetchTriggerRecent();
    recent.value = r.items || [];
    try {
      timers.value = await api.fetchTimers();
    } catch {
      timers.value = { available: false, reason: "上游不可达", timers: [] };
    }
    try {
      mtimers.value = await api.fetchMarvisTimers();
    } catch {
      mtimers.value = { available: false, reason: "上游不可达", timers: [] };
    }
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    loading.value = false;
  }
}

async function fire(preset: string): Promise<void> {
  if (!canEdit.value) {
    ElMessage.warning("仅主控 / Owner 可触发调用");
    return;
  }
  running.value = preset;
  try {
    const res = await api.runTrigger(store.identity.id, { preset });
    last.value = res;
    if (res.ok) ElMessage.success("已触发：" + (res.detail || "已送达"));
    else ElMessage.error("触发失败：" + (res.detail || "未知原因"));
    await load();
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    running.value = "";
  }
}

async function fireCustom(): Promise<void> {
  if (!canEdit.value) {
    ElMessage.warning("仅主控 / Owner 可触发调用");
    return;
  }
  const body = text.value.trim();
  if (!body) {
    ElMessage.warning("请先填写要发送的消息");
    return;
  }
  running.value = "custom";
  try {
    const res = await api.runTrigger(store.identity.id, { preset: "custom", target: target.value, text: body });
    last.value = res;
    if (res.ok) ElMessage.success("已触发：" + (res.detail || "已送达"));
    else ElMessage.error("触发失败：" + (res.detail || "未知原因"));
    await load();
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    running.value = "";
  }
}

async function toggleTimer(row: TimerItem): Promise<void> {
  if (!canEdit.value) return;
  const action = row.active ? "pause" : "resume";
  timerBusy.value = row.id;
  try {
    const res = await api.setTimers(store.identity.id, action, [row.id]);
    if (res.ok) ElMessage.success(`已${action === "pause" ? "停用" : "启用"}：${row.name}`);
    else ElMessage.error("操作失败：" + (res.detail || "未知原因"));
    await load(false);
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    timerBusy.value = "";
  }
}

async function allTimers(action: "pause_all" | "resume_all"): Promise<void> {
  if (!canEdit.value) return;
  try {
    await ElMessageBox.confirm(action === "pause_all" ? "停用全部本机 WorkBuddy 定时任务？" : "启用全部本机 WorkBuddy 定时任务？", "定时任务开关", { type: "warning" });
  } catch {
    return;
  }
  timerBusy.value = "all";
  try {
    const res = await api.setTimers(store.identity.id, action);
    if (res.ok) ElMessage.success(`已${action === "pause_all" ? "停用" : "启用"} ${res.n ?? 0} 条`);
    else ElMessage.error("操作失败：" + (res.detail || "未知原因"));
    await load(false);
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    timerBusy.value = "";
  }
}

async function toggleMTimer(row: MarvisTimerItem): Promise<void> {
  if (!canEdit.value) return;
  const action = row.active ? "pause" : "resume";
  mtimerBusy.value = row.id;
  try {
    const res = await api.setMarvisTimers(store.identity.id, action, [row.id]);
    if (res.ok) ElMessage.success(`已${action === "pause" ? "停用" : "启用"}（写入 yaml）：${row.name}${res.n === 0 ? "（状态未变）" : ""}`);
    else ElMessage.error("操作失败：" + (res.detail || "未知原因"));
    await load(false);
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    mtimerBusy.value = "";
  }
}

async function allMTimers(action: "pause_all" | "resume_all"): Promise<void> {
  if (!canEdit.value) return;
  try {
    await ElMessageBox.confirm(action === "pause_all" ? "停用全部马维斯定时任务（改 6 个 yaml 的 status=0）？" : "启用全部马维斯定时任务（status=1）？", "马维斯定时开关", { type: "warning" });
  } catch {
    return;
  }
  mtimerBusy.value = "all";
  try {
    const res = await api.setMarvisTimers(store.identity.id, action);
    if (res.ok) ElMessage.success(`已${action === "pause_all" ? "停用" : "启用"} ${res.n ?? 0} 条（写入 yaml）`);
    else ElMessage.error("操作失败：" + (res.detail || "未知原因"));
    await load(false);
  } catch (e) {
    ElMessage.error(errText(e));
  } finally {
    mtimerBusy.value = "";
  }
}

onMounted(() => {
  void load(true);
  timer = window.setInterval(() => void load(false), 15000);
});
onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer);
});
</script>

<template>
  <div class="trigger-view">
    <div class="page-head">
      <div>
        <h1 class="page-head__title">触发调用</h1>
        <p class="page-head__desc">
          点一下直接叫醒 AI（不走定时器）：任务中心转发到 TTT 触发台 →
          <code>trigger.py</code> 以 UI 注入方式新建会话（WorkBuddy / 马维斯）。适用于让 W1 立即巡检、入账验收，或让马维斯槽位立刻取件一轮。
        </p>
      </div>
      <div class="head-stats">
        <span class="head-pill" :class="upstreamOk ? 'is-ok' : 'is-warn'"><i /> {{ upstreamOk ? "触发上游可用" : "触发上游不可用" }}</span>
        <span class="head-pill">当前身份 <b class="mono">{{ store.identity.id }}</b> · {{ canEdit ? "可触发" : "只读" }}</span>
        <el-button size="small" :loading="loading" @click="load(true)">
          <el-icon style="margin-right: 4px"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="!canEdit"
      type="info"
      :closable="false"
      show-icon
      title="当前身份只读：仅主控 / Owner（W1 或 owner）可发起触发调用；其余身份可查看最近触发记录。"
    />
    <el-alert
      v-if="info && !info.available"
      type="warning"
      :closable="false"
      show-icon
      :title="`触发上游不可达（${info.upstream || '未配置'}）：请确认 TTT 触发台与反向通道（127.0.0.1:18891 → 8911）在线。`"
    />

    <div class="tg-layout">
      <section class="tc-card tg-card">
        <div class="card-title"><el-icon><VideoPlay /></el-icon>预设触发（一键）</div>
        <div class="tg-presets">
          <button
            v-for="p in presets"
            :key="p.id"
            class="tg-preset"
            :disabled="!canEdit || running !== '' || !upstreamOk"
            @click="fire(p.id)"
          >
            <span class="tg-preset__label">
              {{ p.label }}
              <span class="tg-preset__tag mono">{{ p.target === "wb" ? "WorkBuddy · W1" : "马维斯" }}</span>
            </span>
            <span class="tg-preset__desc">{{ p.desc }}</span>
            <span v-if="running === p.id" class="tg-preset__busy">触发中…（约 15~40 秒）</span>
          </button>
        </div>
        <p class="tg-foot">
          每次触发都是**新建会话**（不打断已有对话）；WorkBuddy 会自动切到 <code>DeepSeek-V4.1-Flash</code>（默认模型 TokenPlan 额度已用尽）。
          触发记录写入 TTT <code>_runtime/hub/trigger_log.jsonl</code>。
        </p>
      </section>

      <section class="tc-card tg-card">
        <div class="card-title">自定义消息</div>
        <div class="tg-form">
          <label>目标</label>
          <el-select v-model="target" size="small" style="width: 100%">
            <el-option v-for="t in targets" :key="t.value" :label="t.label" :value="t.value" />
          </el-select>
          <label>消息（只放「动作 + 指针」，事实留在工作区）</label>
          <el-input
            v-model="text"
            type="textarea"
            :rows="4"
            resize="vertical"
            placeholder="例：mavis-1 立即执行 M1-05：按 _runtime/dispatch/M1-05.md 执行，event=MANUAL-…"
          />
          <el-button type="primary" size="small" :disabled="!canEdit || running !== '' || !upstreamOk" :loading="running === 'custom'" @click="fireCustom">
            发送并触发
          </el-button>
        </div>
        <div v-if="last" class="tg-result">
          <div class="tg-result__head">
            最近一次结果：<b :class="last.ok ? 'ok' : 'bad'">{{ last.ok ? "成功" : "失败" }}</b>
            <span class="mono">{{ last.event || "" }}</span>
          </div>
          <pre>{{ last.detail || "—" }}</pre>
        </div>
      </section>
    </div>

    <section class="tc-card tg-card">
      <div class="card-title">定时任务开关（本机 WorkBuddy · TTT）</div>
      <p class="tg-foot" style="margin: 2px 0 8px">
        停用 = status <code>PAUSED</code>（界面与配置保留，不再被调度）；启用 = <code>ACTIVE</code> 且约 1 分钟后到点。
        只影响 TTT 本机自动化（W1 四档等）；调度器下一 tick 生效（8/9/10/14 点高峰期派发有最多 20 分钟确定性抖动）。
      </p>
      <div v-if="timers && !timers.available" class="tg-foot">定时任务列表不可用：{{ timers.reason || "上游不可达" }}</div>
      <el-table v-else :data="timerList" size="small" style="width: 100%">
        <el-table-column label="状态" width="96">
          <template #default="{ row }">
            <el-tag :type="row.active ? 'success' : 'info'" size="small" effect="plain">{{ row.active ? "ACTIVE" : "PAUSED" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="任务" min-width="210" />
        <el-table-column prop="next_run" label="下次运行" width="104" />
        <el-table-column prop="rrule" label="rrule" min-width="140" show-overflow-tooltip />
        <el-table-column label="操作" width="88">
          <template #default="{ row }">
            <el-button
              size="small"
              :type="row.active ? 'warning' : 'success'"
              plain
              :disabled="!canEdit || !upstreamOk || timerBusy !== ''"
              :loading="timerBusy === row.id"
              @click="toggleTimer(row)"
            >{{ row.active ? "停用" : "启用" }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div style="margin-top: 8px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
        <el-button size="small" :disabled="!canEdit || !upstreamOk || timerBusy !== ''" @click="allTimers('pause_all')">全部停用</el-button>
        <el-button size="small" :disabled="!canEdit || !upstreamOk || timerBusy !== ''" @click="allTimers('resume_all')">全部启用</el-button>
        <span v-if="timers?.identity" class="tg-foot" style="margin: 0">WorkBuddy 登录身份 <span class="mono">{{ timers.identity.slice(0, 8) }}</span></span>
      </div>
    </section>

    <section class="tc-card tg-card">
      <div class="card-title">定时任务开关 · 马维斯（TTT · 6 条 A/B）</div>
      <p class="tg-foot" style="margin: 2px 0 8px">
        改 <code>schedules/*.yaml</code> 的 <code>status</code>（1=启用 / 0=停用，其余内容不动）。
        注意：马维斯客户端是否热读未证实（必要时重启客户端）；且其定时自 12-26 16:20 起未再触发（限流/停摆），启停后不一定马上有下一拍；要马维斯干活优先用上面的「mavis-1/2/3 取件一轮」按钮。
      </p>
      <div v-if="mtimers && !mtimers.available" class="tg-foot">马维斯定时列表不可用：{{ mtimers.reason || "上游不可达" }}</div>
      <el-table v-else :data="mtimerList" size="small" style="width: 100%">
        <el-table-column label="状态" width="92">
          <template #default="{ row }">
            <el-tag :type="row.active ? 'success' : 'info'" size="small" effect="plain">{{ row.active ? "ACTIVE" : "PAUSED" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="任务" min-width="150" />
        <el-table-column prop="time_value" label="cron（time_value）" width="140" />
        <el-table-column prop="last_exec" label="上次执行" width="140" />
        <el-table-column label="操作" width="88">
          <template #default="{ row }">
            <el-button
              size="small"
              :type="row.active ? 'warning' : 'success'"
              plain
              :disabled="!canEdit || !upstreamOk || mtimerBusy !== ''"
              :loading="mtimerBusy === row.id"
              @click="toggleMTimer(row)"
            >{{ row.active ? "停用" : "启用" }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div style="margin-top: 8px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
        <el-button size="small" :disabled="!canEdit || !upstreamOk || mtimerBusy !== ''" @click="allMTimers('pause_all')">全部停用</el-button>
        <el-button size="small" :disabled="!canEdit || !upstreamOk || mtimerBusy !== ''" @click="allMTimers('resume_all')">全部启用</el-button>
        <span v-if="mtimers?.dir" class="tg-foot" style="margin: 0">目录 <span class="mono">{{ mtimers.dir }}</span></span>
      </div>
    </section>

    <section class="tc-card tg-card">
      <div class="card-title">最近触发（来自 TTT 审计）</div>
      <el-table v-if="recent.length" :data="recent" size="small" style="width: 100%">
        <el-table-column prop="ts" label="时间" width="150" />
        <el-table-column prop="target" label="目标" width="80" />
        <el-table-column label="结果" width="70">
          <template #default="{ row }">
            <span :class="row.ok ? 'ok' : 'bad'">{{ row.ok ? "OK" : "失败" }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="head" label="消息首行" min-width="260" show-overflow-tooltip />
        <el-table-column label="会话/方式" width="150">
          <template #default="{ row }">
            <span class="mono">{{ row.info?.session_id ? row.info.session_id.slice(0, 8) : row.info?.method || "—" }}</span>
          </template>
        </el-table-column>
      </el-table>
      <p v-else class="tg-foot">暂无触发记录（或上游不可达）。点上面的预设按钮试一次。</p>
    </section>
  </div>
</template>

<style scoped>
.trigger-view { display: flex; flex-direction: column; gap: 12px; }
.head-stats { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.head-pill {
  display: inline-flex; align-items: center; gap: 5px; height: 26px; padding: 0 10px; border-radius: 999px;
  background: #fff; border: 1px solid var(--tc-line); font-size: 12px; color: var(--tc-muted); white-space: nowrap;
}
.head-pill i { width: 6px; height: 6px; border-radius: 50%; background: var(--tc-muted); }
.head-pill.is-ok { color: #15803d; background: #ecfdf3; }
.head-pill.is-ok i { background: #15803d; }
.head-pill.is-warn { color: #b45309; background: #fff7e6; }
.head-pill.is-warn i { background: #b45309; }
.tg-layout { display: grid; grid-template-columns: 1.15fr 0.85fr; gap: 12px; }
@media (max-width: 900px) { .tg-layout { grid-template-columns: 1fr; } }
.tg-card { padding: 14px 16px; }
.tg-card .card-title { display: flex; align-items: center; gap: 6px; }
.tg-presets { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; margin: 10px 0 8px; }
.tg-preset {
  display: flex; flex-direction: column; align-items: flex-start; gap: 4px; text-align: left;
  padding: 10px 12px; border-radius: 10px; border: 1px solid var(--tc-line); background: #fff; cursor: pointer;
}
.tg-preset:hover:not(:disabled) { border-color: var(--tc-accent, #2f5d8a); }
.tg-preset:disabled { opacity: 0.55; cursor: not-allowed; }
.tg-preset__label { font-size: 13px; font-weight: 600; color: var(--tc-ink, #1f1f1c); display: flex; align-items: center; gap: 6px; }
.tg-preset__tag { font-size: 11px; font-weight: 400; color: var(--tc-muted); border: 1px solid var(--tc-line); border-radius: 4px; padding: 0 4px; }
.tg-preset__desc { font-size: 12px; color: var(--tc-muted); line-height: 1.5; }
.tg-preset__busy { font-size: 12px; color: #b45309; }
.tg-foot { font-size: 12px; color: var(--tc-muted); line-height: 1.6; margin: 6px 0 0; }
.tg-form { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.tg-form label { font-size: 12px; color: var(--tc-muted); margin-top: 4px; }
.tg-form .el-button { align-self: flex-start; margin-top: 6px; }
.tg-result { margin-top: 12px; border-top: 1px dashed var(--tc-line); padding-top: 10px; }
.tg-result__head { font-size: 12px; color: var(--tc-muted); margin-bottom: 6px; display: flex; gap: 8px; align-items: center; }
.tg-result pre { margin: 0; font-size: 12px; line-height: 1.55; white-space: pre-wrap; word-break: break-all; background: #fafaf7; border: 1px solid var(--tc-line); border-radius: 8px; padding: 8px; }
.ok { color: #15803d; }
.bad { color: #a32d2d; }
</style>
