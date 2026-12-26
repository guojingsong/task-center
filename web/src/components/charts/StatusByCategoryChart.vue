<script setup lang="ts">
/** 状态分布：三类任务（元工具 / 作业项目 / 仓内工具）× 八种状态的堆叠横向条形图（AntV G2 5）。 */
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
  category: string;
  status: string;
  count: number;
}

const rows = computed<Row[]>(() => {
  const s = store.summary;
  const meta = store.meta;
  if (!s || !meta) return [];
  const out: Row[] = [];
  for (const c of s.by_category ?? []) {
    for (const st of meta.statuses) {
      const n = c.by_status?.[st.value] ?? 0;
      if (n > 0) out.push({ category: c.label, status: st.label, count: n });
    }
  }
  return out;
});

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
    // G2 体积较大且网关无压缩，按需动态加载：页面骨架先渲染，图表块到位后再绘制
    const { Chart: G2Chart } = await import("@antv/g2");
    if (my !== token || !el.value) return;
    const c = new G2Chart({ container: el.value, autoFit: true });
    chart = c;
    c.coordinate({ transform: [{ type: "transpose" }] });
    c.data(data);
    c.interval()
      .transform({ type: "stackY" })
      .encode("x", "category")
      .encode("y", "count")
      .encode("color", "status");
    c.scale("color", {
      domain: meta.statuses.map((s) => s.label),
      range: meta.statuses.map((s) => s.color),
    });
    c.axis("x", { title: false, tick: false, labelFontSize: 12, labelFill: "#334155" });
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
  <div class="cat-chart">
    <div v-if="!rows.length" class="cat-chart__empty">暂无任务数据</div>
    <template v-else>
      <div ref="el" class="cat-chart__canvas" role="img" aria-label="三类任务的状态分布堆叠条形图" />
      <p v-if="loading" class="cat-chart__loading">正在加载图表组件…</p>
      <p v-if="error" class="cat-chart__error">图表渲染失败：{{ error }}</p>
      <div class="cat-chart__legend">
        <span v-for="s in legendItems" :key="s.value" class="cat-chart__legend-item">
          <i :style="{ background: s.color }" />{{ s.label }}
        </span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.cat-chart {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.cat-chart__canvas {
  width: 100%;
  height: 216px;
}

.cat-chart__empty {
  padding: 36px 12px;
  text-align: center;
  color: var(--tc-faint);
  font-size: 12.5px;
}

.cat-chart__loading {
  margin: 0;
  height: 0;
  overflow: visible;
  font-size: 11.5px;
  color: var(--tc-faint);
  transform: translateY(-120px);
  text-align: center;
  pointer-events: none;
}

.cat-chart__error {
  margin: 6px 0 0;
  font-size: 11.5px;
  color: #dc2626;
}

.cat-chart__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 5px 12px;
  margin-top: 6px;
  padding-top: 9px;
  border-top: 1px dashed var(--tc-line-soft);
  font-size: 11px;
  color: var(--tc-muted);
}

.cat-chart__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.cat-chart__legend-item i {
  width: 8px;
  height: 8px;
  border-radius: 2px;
  flex: none;
}

@media (max-width: 768px) {
  .cat-chart__canvas {
    height: 196px;
  }
}
</style>
