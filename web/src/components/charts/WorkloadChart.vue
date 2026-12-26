<script setup lang="ts">
/** 执行体负载：各执行体在制任务按状态堆叠的柱状图（AntV G2 5）。 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { Chart } from "@antv/g2";
import { useTaskStore } from "../../stores/task";

const store = useTaskStore();
const el = ref<HTMLDivElement | null>(null);
const error = ref("");
const loading = ref(false);
let chart: Chart | null = null;
let token = 0;

interface Row {
  assignee: string;
  status: string;
  count: number;
}

const rows = computed<Row[]>(() => {
  const meta = store.meta;
  if (!meta) return [];
  const labelOf = new Map(meta.statuses.map((s) => [s.value, s.label]));
  const bucket = new Map<string, Map<string, number>>();
  for (const t of store.allTasks) {
    const who = t.assignee || "未指派";
    const label = labelOf.get(t.status) || t.status;
    const inner = bucket.get(who) ?? new Map<string, number>();
    inner.set(label, (inner.get(label) ?? 0) + 1);
    bucket.set(who, inner);
  }
  const out: Row[] = [];
  for (const [who, inner] of bucket) {
    for (const st of meta.statuses) {
      const n = inner.get(st.label) ?? 0;
      if (n > 0) out.push({ assignee: who, status: st.label, count: n });
    }
  }
  return out;
});

const totals = computed(() => {
  const m = new Map<string, number>();
  for (const r of rows.value) m.set(r.assignee, (m.get(r.assignee) ?? 0) + r.count);
  return m;
});

const assignees = computed(() =>
  Array.from(totals.value.entries())
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([id]) => id),
);

const legendItems = computed(() => {
  const meta = store.meta;
  const s = store.summary;
  if (!meta || !s) return [];
  return meta.statuses.filter((st) => (s.by_status?.[st.value] ?? 0) > 0);
});

function dispose(): void {
  if (!chart) return;
  const old = chart;
  chart = null;
  try {
    old.destroy();
  } catch {
    /* 已销毁 */
  }
}

async function renderChart(): Promise<void> {
  const my = ++token;
  dispose();
  error.value = "";
  loading.value = false;
  const container = el.value;
  const meta = store.meta;
  const data = rows.value;
  if (!container || !meta || !data.length) return;
  loading.value = true;
  try {
    const { Chart: G2Chart } = await import("@antv/g2");
    if (my !== token || !el.value) return;
    const c = new G2Chart({ container: el.value, autoFit: true });
    chart = c;
    c.data(data);
    c.interval()
      .transform({ type: "stackY" })
      .encode("x", "assignee")
      .encode("y", "count")
      .encode("color", "status");
    c.scale("x", { domain: assignees.value });
    c.scale("color", {
      domain: meta.statuses.map((s) => s.label),
      range: meta.statuses.map((s) => s.color),
    });
    c.axis("x", { title: false, tick: false, labelFontSize: 11, labelFill: "#475569" });
    c.axis("y", { title: false, labelFontSize: 11, labelFill: "#94a3b8" });
    c.legend(false);
    await c.render();
  } catch (e) {
    if (my === token) error.value = e instanceof Error ? e.message : String(e);
  } finally {
    if (my === token) loading.value = false;
  }
}

onMounted(() => void renderChart());
watch(rows, () => void renderChart(), { flush: "post" });
watch(() => store.meta, () => void renderChart(), { flush: "post" });
onBeforeUnmount(() => {
  token += 1;
  dispose();
});
</script>

<template>
  <div class="workload-chart">
    <div v-if="!rows.length" class="workload-chart__empty">暂无任务数据</div>
    <template v-else>
      <div ref="el" class="workload-chart__canvas" role="img" aria-label="各执行体任务负载堆叠柱状图" />
      <p v-if="loading" class="workload-chart__loading">正在加载图表组件…</p>
      <p v-if="error" class="workload-chart__error">图表渲染失败：{{ error }}</p>
      <div class="workload-chart__legend">
        <span v-for="s in legendItems" :key="s.value" class="workload-chart__legend-item">
          <i :style="{ background: s.color }" />{{ s.label }}
        </span>
        <span v-if="totals.size" class="workload-chart__tip">共 {{ store.allTasks.length }} 项任务 · 按负责人（assignee）聚合</span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.workload-chart {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.workload-chart__canvas {
  width: 100%;
  height: 216px;
}

.workload-chart__empty {
  padding: 36px 12px;
  text-align: center;
  color: var(--tc-faint);
  font-size: 12.5px;
}

.workload-chart__loading {
  margin: 0;
  height: 0;
  overflow: visible;
  font-size: 11.5px;
  color: var(--tc-faint);
  transform: translateY(-120px);
  text-align: center;
  pointer-events: none;
}

.workload-chart__error {
  margin: 6px 0 0;
  font-size: 11.5px;
  color: #dc2626;
}

.workload-chart__legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 12px;
  margin-top: 6px;
  padding-top: 9px;
  border-top: 1px dashed var(--tc-line-soft);
  font-size: 11px;
  color: var(--tc-muted);
}

.workload-chart__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.workload-chart__legend-item i {
  width: 8px;
  height: 8px;
  border-radius: 2px;
  flex: none;
}

.workload-chart__tip {
  margin-left: auto;
  color: var(--tc-faint);
  font-size: 10.5px;
}

@media (max-width: 768px) {
  .workload-chart__canvas {
    height: 200px;
  }

  .workload-chart__tip {
    display: none;
  }
}
</style>
