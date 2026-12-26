<script setup lang="ts">
/**
 * 改进点页：AI 知识改进点（来自 106 个参考项目 → 84 张模式卡 meta/patterns）。
 * 数据源：GET /api/v1/improvements（静态快照 improvements.json + 运行期任务关联）。
 * 每条改进点可一键「转为任务」（POST /api/v1/improvements/{id}/task，幂等），落入 MS-IMPROVE 里程碑。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { Opportunity, Refresh, Search } from "@element-plus/icons-vue";
import { api, ApiError } from "../api";
import { useTaskStore } from "../stores/task";
import type { ImprovementItem, ImprovementsResponse } from "../types";

const store = useTaskStore();
const router = useRouter();

const data = ref<ImprovementsResponse | null>(null);
const loading = ref(false);
const error = ref("");
const busyId = ref<string | null>(null);
const filters = reactive({ q: "", status: "all", group: "all" });
let reqSeq = 0;
let searchTimer: number | null = null;

async function load(): Promise<void> {
  const my = ++reqSeq;
  loading.value = true;
  try {
    const res = await api.fetchImprovements({
      status: filters.status !== "all" ? filters.status : undefined,
      group: filters.group !== "all" ? filters.group : undefined,
      q: filters.q.trim() || undefined,
    });
    if (my !== reqSeq) return;
    data.value = res;
    error.value = "";
  } catch (e) {
    if (my === reqSeq) error.value = e instanceof Error ? e.message : String(e);
  } finally {
    if (my === reqSeq) loading.value = false;
  }
}

function scheduleLoad(): void {
  if (searchTimer !== null) window.clearTimeout(searchTimer);
  searchTimer = window.setTimeout(() => {
    searchTimer = null;
    void load();
  }, 220);
}

watch(() => filters.q, scheduleLoad);
watch(() => [filters.status, filters.group], () => void load());

function clearFilters(): void {
  filters.q = "";
  filters.status = "all";
  filters.group = "all";
}

async function convertToTask(item: ImprovementItem): Promise<void> {
  if (busyId.value) return;
  busyId.value = item.id;
  try {
    const res = await api.improvementToTask(store.identity.id, item.id);
    if (res.created) ElMessage.success(`已创建任务 ${res.task.id}：${res.task.title}`);
    else ElMessage.info(`该改进点已关联任务 ${res.task.id}`);
    await load();
    void store.refresh();
  } catch (e) {
    const msg = e instanceof ApiError || e instanceof Error ? e.message : String(e);
    ElMessage.error(msg);
  } finally {
    busyId.value = null;
  }
}

function openTask(id: string): void {
  void router.push({ path: "/", query: { task: id } });
}

const kpis = computed(() => {
  const d = data.value;
  if (!d) {
    const names = ["改进点", "已落地", "引用模式卡", "关联任务", "已对齐（不改）"];
    return names.map((label) => ({ label, value: "—", sub: "加载中" }));
  }
  const s = d.summary;
  const src = d.source;
  return [
    { label: "改进点", value: String(s.total), sub: `优先改进 ${s.high} · 低优先 ${s.low}` },
    { label: "已落地", value: `${s.implemented} / ${s.total}`, sub: `实施中 ${s.adopted} · 待评估 ${s.open}（待拍板 ${s.decision_required}）` },
    {
      label: "引用模式卡",
      value: `${src.cards_used ?? "—"} / ${src.cards_total ?? "—"}`,
      sub: `adopted ${src.cards_adopted ?? "—"} · verified ${src.cards_verified ?? "—"}`,
    },
    { label: "关联任务", value: String(s.linked), sub: `已转为任务中心任务 ${s.linked} 条` },
    { label: "已对齐（不改）", value: String(d.aligned.length), sub: "与卡片方向一致，无需改动" },
  ];
});

const snapshotText = computed(() => {
  const g = data.value?.generated_at;
  return g ? g.slice(0, 16) : "—";
});

const showCount = computed(() => {
  const d = data.value;
  if (!d) return "";
  return `显示 ${d.summary.filtered} / ${d.summary.total} 条`;
});

const groupTabs = computed(() => {
  const d = data.value;
  const total = d?.summary.total ?? 0;
  const tabs = [{ value: "all", label: "全部", count: total }];
  for (const g of d?.groups ?? []) tabs.push({ value: g.value, label: g.label, count: g.count });
  return tabs;
});

onMounted(() => {
  void load();
  if (!store.meta && !store.loading) void store.bootstrap();
});
onBeforeUnmount(() => {
  if (searchTimer !== null) window.clearTimeout(searchTimer);
});
</script>

<template>
  <div class="imp">
    <div class="page-head">
      <div>
        <h1 class="page-head__title">改进点</h1>
        <p class="page-head__desc">
          AI 知识改进点 · 来自 106 个参考项目 → 84 张模式卡（meta/patterns）的可借鉴做法与采纳状态
        </p>
      </div>
      <div class="page-head__ops">
        <span class="imp-snapshot" :title="`目录快照时间：${data?.generated_at ?? '—'}`">快照 {{ snapshotText }}</span>
        <el-button size="small" :loading="loading" @click="load">
          <el-icon v-if="!loading" style="margin-right: 4px"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <div v-if="error" class="imp-error">
      <el-alert :title="error" type="error" :closable="false" show-icon />
    </div>

    <!-- 总览指标 -->
    <section class="kpi-row tc-card" aria-label="改进点指标">
      <div v-for="k in kpis" :key="k.label" class="kpi">
        <span class="kpi__label">{{ k.label }}</span>
        <b class="kpi__value">{{ k.value }}</b>
        <span class="kpi__sub" :title="k.sub">{{ k.sub }}</span>
      </div>
    </section>

    <!-- 筛选条 -->
    <section class="imp-toolbar tc-card">
      <el-input v-model="filters.q" class="imp-search" placeholder="搜索编号 / 标题 / 模式卡 / 做法 / 现状 / 建议" clearable>
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <div class="imp-tabs" role="tablist" aria-label="分组">
        <button
          v-for="t in groupTabs"
          :key="t.value"
          type="button"
          class="imp-tab"
          :class="{ 'is-active': filters.group === t.value }"
          role="tab"
          :aria-selected="filters.group === t.value"
          @click="filters.group = t.value"
        >
          {{ t.label }}<span class="imp-tab__count">{{ t.count }}</span>
        </button>
      </div>
      <el-select v-model="filters.status" class="imp-status" placeholder="采纳状态" aria-label="采纳状态">
        <el-option label="全部状态" value="all" />
        <el-option
          v-for="s in data?.statuses ?? []"
          :key="s.value"
          :value="s.value"
          :label="`${s.label}（${s.count}）`"
        />
      </el-select>
      <span class="imp-count">{{ showCount }}</span>
      <el-button v-if="filters.q || filters.status !== 'all' || filters.group !== 'all'" size="small" link @click="clearFilters">清空筛选</el-button>
    </section>

    <!-- 改进点列表 -->
    <section class="imp-list" aria-live="polite">
      <p v-if="loading && !data" class="imp-loading">正在加载改进点…</p>
      <template v-else-if="data">
        <article
          v-for="it in data.items"
          :key="it.id"
          class="imp-card tc-card"
          :class="{ 'is-low': it.group === 'low' }"
        >
          <header class="imp-card__head">
            <span class="imp-id">{{ it.id }}</span>
            <span
              class="imp-pill"
              :style="{ color: it.priority_color, background: `${it.priority_color}14`, borderColor: `${it.priority_color}33` }"
            >{{ it.priority_label }}</span>
            <span
              class="imp-pill imp-pill--status"
              :style="{ color: it.status_color, background: `${it.status_color}14`, borderColor: `${it.status_color}33` }"
            >
              <i class="imp-pill__dot" :style="{ background: it.status_color }" />{{ it.status_label }}
            </span>
            <span class="imp-cat" :style="{ color: it.category_color, background: `${it.category_color}12` }">{{ it.category_label }}</span>
            <span v-if="it.decision" class="imp-flag imp-flag--decision">待拍板</span>
            <span class="imp-card__ops">
              <el-tooltip
                v-if="!store.identity || store.identity.role !== 'owner'"
                :content="`当前身份 ${store.identity.id} 不是主控 / Owner，转为任务需要切换到 W1 / owner`"
                placement="top"
              >
                <el-button size="small" :loading="busyId === it.id" @click="convertToTask(it)">
                  <el-icon style="margin-right: 3px"><Opportunity /></el-icon>转为任务
                </el-button>
              </el-tooltip>
              <el-button v-else size="small" :loading="busyId === it.id" @click="convertToTask(it)">
                <el-icon v-if="busyId !== it.id" style="margin-right: 3px"><Opportunity /></el-icon>{{ it.linked_tasks.length ? "再转任务" : "转为任务" }}
              </el-button>
            </span>
          </header>

          <h3 class="imp-card__title">{{ it.title }}</h3>

          <div class="imp-patterns">
            <span
              v-for="c in it.card_meta"
              :key="c.no"
              class="imp-pattern"
              :title="`${c.title}\n${c.v2_landing ? `V2 落点：${c.v2_landing}` : ''}\n${c.file}`"
            >
              <b>{{ c.no }}</b>
              <i class="imp-pattern__st" :class="c.card_status === 'adopted' ? 'is-adopted' : 'is-verified'">{{ c.card_status }}</i>
            </span>
            <span v-if="it.card_meta[0]?.v2_landing" class="imp-pattern__landing">V2 落点：{{ it.card_meta[0].v2_landing }}</span>
          </div>

          <div class="imp-grid">
            <div class="imp-block imp-block--approach">
              <h4>做法（借鉴）</h4>
              <p>{{ it.approach }}</p>
            </div>
            <div class="imp-block imp-block--current">
              <h4>我们当前情况</h4>
              <p>{{ it.current }}</p>
            </div>
            <div class="imp-block imp-block--suggestion">
              <h4>建议改法</h4>
              <p>{{ it.suggestion }}</p>
            </div>
          </div>

          <div v-if="it.decision" class="imp-decision">
            <b>待拍板</b>
            <span>{{ it.decision }}</span>
          </div>

          <div v-if="it.implemented" class="imp-done">
            <div class="imp-done__head">
              <b>已落地</b>
              <span class="imp-done__at">{{ it.implemented.at }}</span>
            </div>
            <p>{{ it.implemented.summary }}</p>
            <ul class="imp-done__api">
              <li v-for="a in it.implemented.api" :key="a">{{ a }}</li>
            </ul>
            <p class="imp-done__tests"><span>测试</span>{{ it.implemented.tests }}</p>
          </div>

          <footer class="imp-card__foot">
            <span class="imp-foot__label">关联任务</span>
            <template v-if="it.linked_tasks.length">
              <button
                v-for="t in it.linked_tasks"
                :key="t.id"
                type="button"
                class="imp-task"
                :title="`打开任务 ${t.id}：${t.title}`"
                @click="openTask(t.id)"
              >
                <span class="imp-task__id">{{ t.id }}</span>
                <span class="imp-task__st" :style="{ color: t.status_color, background: `${t.status_color}14` }">{{ t.status_label }}</span>
                <span class="imp-task__title">{{ t.title }}</span>
              </button>
            </template>
            <span v-else class="imp-foot__empty">尚未转为任务中心任务</span>
          </footer>
        </article>

        <div v-if="!data.items.length" class="imp-empty tc-card">
          没有符合条件的改进点。<el-button link type="primary" @click="clearFilters">清空筛选</el-button>
        </div>
      </template>
    </section>

    <!-- 已对齐 + 使用方式 -->
    <section v-if="data" class="imp-extra">
      <article class="tc-card imp-panel">
        <header class="imp-panel__head">
          <h3>已对齐（不必改）</h3>
          <span>与卡片方向一致、无需改动的部分</span>
        </header>
        <ul class="imp-aligned">
          <li v-for="a in data.aligned" :key="a.key">
            <b>{{ a.title }}</b>
            <span>{{ a.detail }}</span>
          </li>
        </ul>
      </article>

      <article class="tc-card imp-panel">
        <header class="imp-panel__head">
          <h3>怎么用这些结论</h3>
          <span>卡片检索、落地顺序与 V2 流程</span>
        </header>
        <ul class="imp-usage">
          <li v-for="(u, i) in data.usage" :key="i">{{ u }}</li>
        </ul>
        <p v-if="data.process?.note" class="imp-process">
          <b>流程提示</b>
          <span>{{ data.process.note }}</span>
        </p>
        <p class="imp-source">
          来源：<code>{{ data.source.patterns_dir || "meta/patterns" }}</code>（{{ data.source.cards_total ?? "—" }} 张卡：adopted
          {{ data.source.cards_adopted ?? "—" }} · verified {{ data.source.cards_verified ?? "—" }}；本页引用 {{ data.source.cards_used ?? "—" }} 张）·
          目录快照 {{ snapshotText }} · 重新生成：<code>python scripts/build_improvements.py</code>
        </p>
      </article>
    </section>
  </div>
</template>

<style scoped>
.imp {
  min-width: 0;
}

.imp-snapshot {
  font-size: 11.5px;
  color: var(--tc-faint);
  white-space: nowrap;
  margin-right: 4px;
}

.imp-error {
  margin-bottom: 12px;
}

/* ---------- KPI 条 ---------- */
.kpi-row {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  margin-bottom: 14px;
  overflow: hidden;
}

.kpi {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding: 13px 16px 12px;
  position: relative;
}

.kpi + .kpi::before {
  content: "";
  position: absolute;
  left: 0;
  top: 16px;
  bottom: 16px;
  width: 1px;
  background: var(--tc-line-soft);
}

.kpi__label {
  font-size: 12px;
  color: var(--tc-muted);
}

.kpi__value {
  font-size: 22px;
  line-height: 1.2;
  font-weight: 700;
  color: var(--tc-ink);
  font-variant-numeric: tabular-nums;
}

.kpi__sub {
  font-size: 11.5px;
  color: var(--tc-faint);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 筛选条 ---------- */
.imp-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  margin-bottom: 12px;
}

.imp-search {
  width: 320px;
  max-width: 100%;
}

.imp-tabs {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  background: var(--tc-line-soft);
  border-radius: 10px;
}

.imp-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--tc-muted);
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.15s, color 0.15s;
}

.imp-tab.is-active {
  background: #fff;
  color: var(--tc-primary);
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.imp-tab__count {
  font-size: 11px;
  color: var(--tc-faint);
  font-variant-numeric: tabular-nums;
}

.imp-tab.is-active .imp-tab__count {
  color: var(--tc-primary);
}

.imp-status {
  width: 150px;
}

.imp-count {
  margin-left: auto;
  font-size: 12px;
  color: var(--tc-faint);
  white-space: nowrap;
}

/* ---------- 改进点卡片 ---------- */
.imp-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 14px;
}

.imp-loading,
.imp-empty {
  padding: 26px 18px;
  text-align: center;
  font-size: 13px;
  color: var(--tc-muted);
}

.imp-card {
  padding: 14px 16px 12px;
  min-width: 0;
}

.imp-card.is-low {
  border-left: 3px solid #cbd5e1;
}

.imp-card__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.imp-id {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 34px;
  height: 24px;
  padding: 0 7px;
  border-radius: 7px;
  background: var(--tc-primary);
  color: #fff;
  font-size: 12.5px;
  font-weight: 700;
  letter-spacing: 0.02em;
  font-variant-numeric: tabular-nums;
}

.imp-card.is-low .imp-id {
  background: #94a3b8;
}

.imp-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}

.imp-pill__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.imp-cat {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}

.imp-flag--decision {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 700;
  color: #b45309;
  background: #fef3c7;
  border: 1px dashed #f59e0b;
  white-space: nowrap;
}

.imp-card__ops {
  margin-left: auto;
}

.imp-card__title {
  margin: 9px 0 8px;
  font-size: 15px;
  font-weight: 650;
  color: var(--tc-ink);
  line-height: 1.45;
}

.imp-patterns {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  margin-bottom: 10px;
}

.imp-pattern {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 7px;
  border: 1px solid var(--tc-line);
  border-radius: 7px;
  background: #f8fafc;
  font-size: 11.5px;
  cursor: default;
}

.imp-pattern b {
  font-family: var(--tc-mono);
  font-weight: 600;
  color: var(--tc-text);
}

.imp-pattern__st {
  font-style: normal;
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 5px;
  border-radius: 4px;
}

.imp-pattern__st.is-verified {
  color: #475569;
  background: #e2e8f0;
}

.imp-pattern__st.is-adopted {
  color: #15803d;
  background: #dcfce7;
}

.imp-pattern__landing {
  font-size: 11.5px;
  color: var(--tc-faint);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}

.imp-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.imp-block {
  border-radius: 10px;
  padding: 9px 11px 10px;
  border-left: 3px solid #cbd5e1;
  background: #f8fafc;
  min-width: 0;
}

.imp-block--approach {
  border-left-color: #3451b2;
  background: #f5f7ff;
}

.imp-block--current {
  border-left-color: #94a3b8;
  background: #f8fafc;
}

.imp-block--suggestion {
  border-left-color: #0f766e;
  background: #f0fdfa;
}

.imp-block h4 {
  margin: 0 0 4px;
  font-size: 11.5px;
  font-weight: 700;
  letter-spacing: 0.02em;
  color: var(--tc-muted);
}

.imp-block p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--tc-text);
  word-break: break-word;
}

.imp-decision {
  display: flex;
  gap: 8px;
  margin-top: 10px;
  padding: 8px 11px;
  border-radius: 10px;
  background: #fffbeb;
  border: 1px dashed #f59e0b;
  font-size: 12.5px;
  line-height: 1.6;
  color: #78350f;
}

.imp-decision b {
  flex: none;
  color: #b45309;
}

.imp-done {
  margin-top: 10px;
  padding: 9px 11px 10px;
  border-radius: 10px;
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  font-size: 12.5px;
  line-height: 1.65;
  color: #14532d;
}

.imp-done__head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 3px;
}

.imp-done__head b {
  font-size: 12px;
  font-weight: 700;
  color: #15803d;
}

.imp-done__at {
  font-size: 11.5px;
  color: #4d7c0f;
  font-family: var(--tc-mono);
}

.imp-done p {
  margin: 0;
  /* 长字段名（如 target_last_heartbeat_at）不换行会在 390px 下撑宽整页（手机布局视口被撑到 509px） */
  overflow-wrap: anywhere;
  word-break: break-word;
}

.imp-done__api {
  margin: 5px 0 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.imp-done__api li {
  font-family: var(--tc-mono);
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 5px;
  background: #dcfce7;
  color: #166534;
  word-break: break-all;
}

.imp-done__tests {
  margin-top: 6px !important;
  font-size: 11.5px;
  color: #3f6212;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.imp-done__tests span {
  display: inline-block;
  margin-right: 6px;
  font-weight: 700;
}

.imp-card__foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed var(--tc-line);
}

.imp-foot__label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--tc-muted);
}

.imp-foot__empty {
  font-size: 12px;
  color: var(--tc-faint);
}

.imp-task {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--tc-line);
  border-radius: 8px;
  background: #fff;
  font-size: 12px;
  color: var(--tc-text);
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}

.imp-task:hover {
  border-color: var(--tc-primary);
  background: var(--tc-primary-soft);
}

.imp-task__id {
  font-family: var(--tc-mono);
  font-weight: 600;
  color: var(--tc-primary);
}

.imp-task__st {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 5px;
  border-radius: 4px;
  white-space: nowrap;
}

.imp-task__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}

/* ---------- 已对齐 / 使用方式 ---------- */
.imp-extra {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
}

.imp-panel {
  padding: 13px 16px 14px;
  min-width: 0;
}

.imp-panel__head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 8px;
}

.imp-panel__head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  color: var(--tc-ink);
}

.imp-panel__head span {
  font-size: 11.5px;
  color: var(--tc-faint);
}

.imp-aligned,
.imp-usage {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.imp-aligned li {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: 9px;
  background: #f8fafc;
  font-size: 12.5px;
  line-height: 1.6;
}

.imp-aligned b {
  color: var(--tc-ink);
  font-weight: 650;
}

.imp-aligned span {
  color: var(--tc-muted);
}

.imp-usage {
  gap: 7px;
  padding-left: 18px;
  list-style: disc;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--tc-text);
}

.imp-usage li::marker {
  color: var(--tc-faint);
}

.imp-process {
  display: flex;
  gap: 8px;
  margin: 10px 0 0;
  padding: 8px 10px;
  border-radius: 9px;
  background: #fffbeb;
  border: 1px dashed #f59e0b;
  font-size: 12px;
  line-height: 1.6;
  color: #78350f;
}

.imp-process b {
  flex: none;
  color: #b45309;
}

.imp-source {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--tc-faint);
  word-break: break-word;
}

.imp-source code {
  font-family: var(--tc-mono);
  font-size: 11px;
  color: var(--tc-muted);
  background: var(--tc-line-soft);
  border-radius: 4px;
  padding: 1px 5px;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1180px) {
  .kpi-row {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .kpi:nth-child(4) {
    border-top: 1px solid var(--tc-line-soft);
  }

  .kpi:nth-child(5) {
    border-top: 1px solid var(--tc-line-soft);
  }

  .imp-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .imp-block--suggestion {
    grid-column: 1 / -1;
  }

  .imp-extra {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 768px) {
  .imp-snapshot {
    display: none;
  }

  .kpi-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .kpi {
    padding: 11px 13px 10px;
  }

  .kpi:nth-child(odd)::before {
    display: none;
  }

  .kpi:nth-child(n + 3) {
    border-top: 1px solid var(--tc-line-soft);
  }

  .kpi:last-child {
    grid-column: 1 / -1;
  }

  .kpi__value {
    font-size: 19px;
  }

  .imp-toolbar {
    gap: 8px;
    padding: 10px 12px;
  }

  .imp-search {
    width: 100%;
    flex: 1 1 100%;
  }

  .imp-tabs {
    flex: 1 1 auto;
    overflow-x: auto;
    max-width: 100%;
  }

  .imp-status {
    width: 138px;
  }

  .imp-count {
    margin-left: 0;
  }

  .imp-card {
    padding: 12px 12px 11px;
  }

  .imp-id {
    min-width: 32px;
    height: 23px;
    font-size: 12px;
  }

  .imp-card__title {
    font-size: 14.5px;
  }

  .imp-card__ops {
    margin-left: 0;
    flex: 1 1 100%;
  }

  .imp-card__ops .el-button {
    width: 100%;
  }

  .imp-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .imp-block--suggestion {
    grid-column: auto;
  }

  .imp-task__title {
    max-width: 180px;
  }
}
</style>
