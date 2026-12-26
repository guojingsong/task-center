<script setup lang="ts">
/**
 * 概览页：三类任务结构 + 项目管理图表一期。
 * 图表：里程碑节奏（自绘时间条）、状态分布（G2）、执行体负载（G2）、验收项完成率（自绘进度条）、依赖关系（G6，空态）。
 */
import { computed, onMounted } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { Refresh } from "@element-plus/icons-vue";
import GanttTimeline from "../components/GanttTimeline.vue";
import DependencyGraph from "../components/charts/DependencyGraph.vue";
import StatusByCategoryChart from "../components/charts/StatusByCategoryChart.vue";
import WorkloadChart from "../components/charts/WorkloadChart.vue";
import { useTaskStore } from "../stores/task";

const store = useTaskStore();
const router = useRouter();

const CATEGORY_FALLBACK: Record<string, { label: string; color: string; desc: string }> = {
  meta: { label: "元工具", color: "#3451b2", desc: "V2 本体：元项目、管理台、四域框架、模式库与治理" },
  project: { label: "作业项目", color: "#0f766e", desc: "V2 管理的 product / demo 项目（代码在 rhgc-projects）" },
  tool: { label: "仓内工具", color: "#b45309", desc: "V2 自用工具：RS / CD / KB / 任务中心 / 网关 / 看护（代码在 V2 仓内）" },
};

interface CatCard {
  key: string;
  label: string;
  color: string;
  desc: string;
  total: number;
  started: number;
  review: number;
  done: number;
  rate: number;
  segs: { key: string; label: string; n: number; pct: number; color: string }[];
}

const categoryCards = computed<CatCard[]>(() => {
  const list = store.summary?.by_category ?? [];
  const metaCats = store.meta?.categories ?? [];
  const statuses = store.meta?.statuses ?? [];
  const keys = metaCats.length ? metaCats.map((c) => c.value) : ["meta", "project", "tool"];
  return keys.map((key) => {
    const c = list.find((x) => x.category === key);
    const m = metaCats.find((x) => x.value === key) || CATEGORY_FALLBACK[key] || { label: key, color: "#64748b", desc: "" };
    const by: Record<string, number> = (c?.by_status as Record<string, number> | undefined) ?? {};
    const total = c?.total ?? 0;
    const segs: CatCard["segs"] = [];
    for (const s of statuses) {
      const n = by[s.value] ?? 0;
      if (n > 0) segs.push({ key: s.value, label: s.label, n, pct: total ? (n / total) * 100 : 0, color: s.color });
    }
    const cancelled = by.cancelled ?? 0;
    const done = by.done ?? 0;
    const denom = total - cancelled;
    return {
      key,
      label: m.label,
      color: m.color,
      desc: m.desc || CATEGORY_FALLBACK[key]?.desc || "",
      total,
      started: (by.started ?? 0) + (by.blocked ?? 0),
      review: by.review ?? 0,
      done,
      rate: denom > 0 ? Math.round((done / denom) * 100) : 0,
      segs,
    };
  });
});

const kpis = computed(() => {
  const s = store.summary;
  if (!s) {
    return [
      { key: "total", label: "任务总数", value: "—", sub: "加载中" },
      { key: "rate", label: "完成率", value: "—", sub: "已完成 / 非取消" },
      { key: "progress", label: "平均进度", value: "—", sub: "按任务进度均值" },
      { key: "ac", label: "验收项完成率", value: "—", sub: "已完成 / 全部验收项" },
      { key: "agents", label: "执行体在线", value: "—", sub: "心跳判定" },
    ];
  }
  const acTotal = s.totals.subtasks;
  const acDone = s.totals.subtasks_done;
  return [
    { key: "total", label: "任务总数", value: String(s.totals.tasks), sub: `${s.totals.mainlines} 条主线 · ${s.totals.milestones} 个里程碑` },
    { key: "rate", label: "完成率", value: `${s.done_rate}%`, sub: `已完成 ${s.by_status.done} / 非取消 ${s.non_cancelled}` },
    { key: "progress", label: "平均进度", value: `${s.avg_progress}%`, sub: `在制 WIP ${s.wip}（进行中 + 待验收 + 阻塞）` },
    { key: "ac", label: "验收项完成率", value: acTotal ? `${Math.round((acDone / acTotal) * 100)}%` : "—", sub: `${acDone} / ${acTotal} 项验收项` },
    { key: "agents", label: "执行体在线", value: `${s.agents.online}/${s.agents.total}`, sub: `在线判定：${store.meta?.heartbeat_ttl_s ?? 180} 秒内有心跳` },
  ];
});

interface AccRow {
  key: string;
  label: string;
  color: string;
  done: number;
  total: number;
  pct: number;
  taskCount: number;
  withAc: number;
  noAc: number;
}

const acceptanceRows = computed<AccRow[]>(() => {
  const metaCats = store.meta?.categories ?? [];
  const keys = metaCats.length ? metaCats.map((c) => ({ value: c.value, label: c.label, color: c.color })) : [
    { value: "meta", label: "元工具", color: CATEGORY_FALLBACK.meta.color },
    { value: "project", label: "作业项目", color: CATEGORY_FALLBACK.project.color },
    { value: "tool", label: "仓内工具", color: CATEGORY_FALLBACK.tool.color },
  ];
  return keys.map((c) => {
    const tasks = store.allTasks.filter((t) => t.category === c.value);
    let done = 0;
    let total = 0;
    let withAc = 0;
    let noAc = 0;
    for (const t of tasks) {
      const tt = t.subtask_total || 0;
      const dd = t.subtask_done || 0;
      total += tt;
      done += dd;
      if (tt > 0) withAc += 1;
      else noAc += 1;
    }
    return {
      key: c.value,
      label: c.label,
      color: c.color,
      done,
      total,
      pct: total ? Math.round((done / total) * 100) : 0,
      taskCount: tasks.length,
      withAc,
      noAc,
    };
  });
});

const acceptanceTotal = computed(() => {
  let done = 0;
  let total = 0;
  for (const r of acceptanceRows.value) {
    done += r.done;
    total += r.total;
  }
  return { done, total, pct: total ? Math.round((done / total) * 100) : 0 };
});

function goCategory(key: string): void {
  store.filters.keyword = "";
  store.filters.status = "all";
  store.filters.assignee = "all";
  store.filters.hideDone = false;
  store.filters.mainline = "all";
  store.filters.category = key;
  void router.push("/");
}

function refresh(): void {
  void store.refreshAll();
  ElMessage.success("已刷新");
}

onMounted(() => {
  if (!store.tree && !store.loading) void store.bootstrap();
});
</script>

<template>
  <div class="overview">
    <div class="page-head">
      <div>
        <h1 class="page-head__title">概览</h1>
        <p class="page-head__desc">三类任务的结构、节奏与负载 · 数据随 SSE 实时刷新</p>
      </div>
      <div class="page-head__ops">
        <el-button size="small" :loading="store.refreshing" @click="refresh">
          <el-icon v-if="!store.refreshing" style="margin-right: 4px"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <div v-if="store.lastError && !store.tree" class="ov-error">
      <el-alert :title="store.lastError" type="error" :closable="false" show-icon />
    </div>

    <!-- 总览指标 -->
    <section class="kpi-row tc-card" aria-label="总览指标">
      <div v-for="k in kpis" :key="k.key" class="kpi">
        <span class="kpi__label">{{ k.label }}</span>
        <b class="kpi__value">{{ k.value }}</b>
        <span class="kpi__sub" :title="k.sub">{{ k.sub }}</span>
      </div>
    </section>

    <!-- 三类任务卡片 -->
    <section class="cat-row" aria-label="三类任务">
      <article
        v-for="c in categoryCards"
        :key="c.key"
        class="cat-card tc-card"
        :style="{ '--cat': c.color }"
        role="button"
        tabindex="0"
        :aria-label="`查看${c.label}任务`"
        @click="goCategory(c.key)"
        @keydown.enter="goCategory(c.key)"
      >
        <header class="cat-card__head">
          <span class="cat-card__name"><i class="cat-card__dot" />{{ c.label }}</span>
          <span class="cat-card__total">{{ c.total }}<em>项</em></span>
        </header>
        <p class="cat-card__desc">{{ c.desc }}</p>
        <div class="cat-card__bar" :title="c.segs.map((s) => `${s.label} ${s.n}`).join(' · ')">
          <i v-for="s in c.segs" :key="s.key" :style="{ width: `${s.pct}%`, background: s.color }" />
          <span v-if="!c.total" class="cat-card__bar-empty" />
        </div>
        <footer class="cat-card__foot">
          <span class="cat-card__stat">进行中 <b>{{ c.started }}</b></span>
          <span class="cat-card__stat">待验收 <b>{{ c.review }}</b></span>
          <span class="cat-card__stat">完成 <b>{{ c.done }}</b></span>
          <span class="cat-card__rate">完成率 {{ c.rate }}%</span>
          <span class="cat-card__go">查看任务树 →</span>
        </footer>
      </article>
    </section>

    <!-- 图表 -->
    <section class="ov-grid">
      <article class="ov-card tc-card ov-span-12">
        <header class="ov-head">
          <h3 class="ov-title">里程碑节奏</h3>
          <span class="ov-sub">按 创建 → 开始 → 提交验收 → 验收通过 → 完成 的实际时间戳绘制（本地时间）；未结束任务以当前时刻为右端</span>
        </header>
        <GanttTimeline />
      </article>

      <article class="ov-card tc-card ov-span-7">
        <header class="ov-head">
          <h3 class="ov-title">三类任务 × 状态分布</h3>
          <span class="ov-sub">每类任务在 8 个状态上的数量构成</span>
        </header>
        <StatusByCategoryChart />
      </article>

      <article class="ov-card tc-card ov-span-5">
        <header class="ov-head">
          <h3 class="ov-title">执行体负载</h3>
          <span class="ov-sub">各负责人名下任务的状态构成</span>
        </header>
        <WorkloadChart />
      </article>

      <article class="ov-card tc-card ov-span-5">
        <header class="ov-head">
          <h3 class="ov-title">验收项完成率</h3>
          <span class="ov-sub">按任务类别汇总 subtask_done / subtask_total</span>
        </header>
        <div v-if="!store.allTasks.length" class="ov-empty">暂无任务数据</div>
        <div v-else class="acc-list">
          <div v-for="r in acceptanceRows" :key="r.key" class="acc-row">
            <div class="acc-row__head">
              <span class="acc-row__name"><i :style="{ background: r.color }" />{{ r.label }}</span>
              <span class="acc-row__nums"><b>{{ r.total ? `${r.pct}%` : "—" }}</b><span v-if="r.total"> · {{ r.done }}/{{ r.total }} 项</span></span>
            </div>
            <div class="acc-row__bar">
              <i :style="{ width: `${r.pct}%`, background: r.color }" />
            </div>
            <div class="acc-row__sub">
              {{ r.taskCount }} 项任务 · {{ r.withAc }} 项设了验收项<template v-if="r.noAc"> · {{ r.noAc }} 项未设验收项</template>
            </div>
          </div>
          <div class="acc-total">
            <span>全部任务合计</span>
            <b>{{ acceptanceTotal.pct }}%</b>
            <span class="acc-total__detail">{{ acceptanceTotal.done }} / {{ acceptanceTotal.total }} 项验收项</span>
          </div>
        </div>
      </article>

      <article class="ov-card tc-card ov-span-7">
        <header class="ov-head">
          <h3 class="ov-title">任务依赖关系</h3>
          <span class="ov-sub">depends_on：前置任务 → 后继任务（AntV G6，按需加载）</span>
        </header>
        <DependencyGraph />
      </article>
    </section>
  </div>
</template>

<style scoped>
.overview {
  min-width: 0;
}

.page-head__ops {
  display: flex;
  align-items: center;
  gap: 6px;
}

.ov-error {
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
  font-size: 11.5px;
  color: var(--tc-muted);
  font-weight: 500;
}

.kpi__value {
  font-size: 24px;
  font-weight: 700;
  color: var(--tc-ink);
  line-height: 1.2;
  letter-spacing: -0.01em;
  font-variant-numeric: tabular-nums;
}

.kpi__sub {
  font-size: 11px;
  color: var(--tc-faint);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 三类任务卡片 ---------- */
.cat-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 14px;
}

.cat-card {
  --cat: #3451b2;
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px 16px 12px;
  cursor: pointer;
  overflow: hidden;
  transition: transform 0.16s ease, box-shadow 0.16s ease, border-color 0.16s ease;
}

.cat-card::before {
  content: "";
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: var(--cat);
}

.cat-card:hover {
  transform: translateY(-1px);
  border-color: color-mix(in srgb, var(--cat) 35%, var(--tc-line));
  box-shadow: var(--tc-shadow-pop);
}

.cat-card__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.cat-card__name {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 14px;
  font-weight: 700;
  color: var(--tc-ink);
}

.cat-card__dot {
  width: 9px;
  height: 9px;
  border-radius: 3px;
  background: var(--cat);
  flex: none;
}

.cat-card__total {
  font-size: 24px;
  font-weight: 700;
  color: var(--cat);
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.cat-card__total em {
  font-style: normal;
  font-size: 11px;
  font-weight: 500;
  color: var(--tc-faint);
  margin-left: 3px;
}

.cat-card__desc {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.55;
  color: var(--tc-muted);
  min-height: 36px;
}

.cat-card__bar {
  display: flex;
  height: 8px;
  border-radius: 999px;
  background: #eef1f6;
  overflow: hidden;
  gap: 1px;
}

.cat-card__bar i {
  display: block;
  height: 100%;
  min-width: 2px;
}

.cat-card__bar-empty {
  flex: 1;
  background: #eef1f6;
}

.cat-card__foot {
  display: flex;
  align-items: center;
  gap: 5px 10px;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--tc-muted);
}

.cat-card__stat b {
  color: var(--tc-text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.cat-card__rate {
  color: var(--tc-text);
  font-weight: 600;
}

.cat-card__go {
  margin-left: auto;
  color: var(--cat);
  font-weight: 600;
  white-space: nowrap;
}

/* ---------- 图表栅格 ---------- */
.ov-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 14px;
}

.ov-span-12 {
  grid-column: span 12;
}
.ov-span-7 {
  grid-column: span 7;
}
.ov-span-5 {
  grid-column: span 5;
}

.ov-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 15px 18px 13px;
}

.ov-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.ov-title {
  margin: 0;
  font-size: 14.5px;
  font-weight: 650;
  color: var(--tc-ink);
  display: inline-flex;
  align-items: center;
  gap: 7px;
}

.ov-title::before {
  content: "";
  width: 3px;
  height: 13px;
  border-radius: 999px;
  background: linear-gradient(180deg, #3451b2, #8b5cf6);
}

.ov-sub {
  font-size: 11.5px;
  color: var(--tc-faint);
}

.ov-empty {
  padding: 36px 12px;
  text-align: center;
  color: var(--tc-faint);
  font-size: 12.5px;
}

/* ---------- 验收项完成率 ---------- */
.acc-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.acc-row__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 5px;
}

.acc-row__name {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--tc-text);
}

.acc-row__name i {
  width: 8px;
  height: 8px;
  border-radius: 2px;
  flex: none;
}

.acc-row__nums {
  font-size: 12px;
  color: var(--tc-muted);
  font-variant-numeric: tabular-nums;
}

.acc-row__nums b {
  color: var(--tc-ink);
  font-size: 14px;
}

.acc-row__bar {
  height: 9px;
  border-radius: 999px;
  background: #eef1f6;
  overflow: hidden;
}

.acc-row__bar i {
  display: block;
  height: 100%;
  border-radius: 999px;
  transition: width 0.3s ease;
}

.acc-row__sub {
  margin-top: 4px;
  font-size: 11px;
  color: var(--tc-faint);
}

.acc-total {
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding-top: 10px;
  border-top: 1px dashed var(--tc-line-soft);
  font-size: 12px;
  color: var(--tc-muted);
}

.acc-total b {
  font-size: 16px;
  color: var(--tc-primary);
  font-variant-numeric: tabular-nums;
}

.acc-total__detail {
  margin-left: auto;
  color: var(--tc-faint);
  font-size: 11px;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1180px) {
  .kpi-row {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .kpi:nth-child(4)::before {
    display: none;
  }

  .kpi:nth-child(n + 4) {
    border-top: 1px solid var(--tc-line-soft);
  }

  .ov-span-12,
  .ov-span-7,
  .ov-span-5 {
    grid-column: span 12;
  }
}

@media (max-width: 768px) {
  .kpi-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .kpi + .kpi::before {
    display: none;
  }

  .kpi:nth-child(even) {
    border-left: 1px solid var(--tc-line-soft);
  }

  .kpi:nth-child(n + 3) {
    border-top: 1px solid var(--tc-line-soft);
  }

  .kpi:nth-child(5) {
    grid-column: span 2;
    border-left: 0;
  }

  .kpi {
    padding: 11px 13px 10px;
  }

  .kpi__value {
    font-size: 21px;
  }

  .cat-row {
    grid-template-columns: 1fr;
    gap: 10px;
    margin-bottom: 12px;
  }

  .cat-card {
    padding: 12px 13px 11px 15px;
  }

  .cat-card__desc {
    min-height: 0;
  }

  .ov-grid {
    gap: 12px;
  }

  .ov-card {
    padding: 13px 13px 12px;
  }

  .ov-head {
    margin-bottom: 8px;
  }

  .ov-sub {
    font-size: 11px;
    line-height: 1.55;
  }
}
</style>
