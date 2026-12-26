<script setup lang="ts">
/**
 * 任务依赖关系图（AntV G6 5，按需动态加载）。
 * 当前数据没有 depends_on 时显示空态说明，不加载 G6 代码块，避免无谓体积。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { Connection } from "@element-plus/icons-vue";
import { useTaskStore } from "../../stores/task";

interface GraphLike {
  destroy: () => void;
  render: () => Promise<unknown>;
}

const store = useTaskStore();
const el = ref<HTMLDivElement | null>(null);
const error = ref("");
const loading = ref(false);
let graph: GraphLike | null = null;
let token = 0;

const edges = computed<{ source: string; target: string }[]>(() => {
  const out: { source: string; target: string }[] = [];
  for (const t of store.allTasks) {
    for (const dep of t.depends_on || []) out.push({ source: dep, target: t.id });
  }
  return out;
});

const nodes = computed(() => {
  const involved = new Set<string>();
  for (const e of edges.value) {
    involved.add(e.source);
    involved.add(e.target);
  }
  return store.allTasks
    .filter((t) => involved.has(t.id))
    .map((t) => ({ id: t.id, data: { label: t.id, color: t.status_color || t.category_color || "#3451b2", title: t.title } }));
});

function dispose(): void {
  if (!graph) return;
  const old = graph;
  graph = null;
  try {
    old.destroy();
  } catch {
    /* 已销毁 */
  }
}

async function renderGraph(): Promise<void> {
  const my = ++token;
  dispose();
  error.value = "";
  loading.value = false;
  if (!edges.value.length) return;
  const container = el.value;
  if (!container) return;
  loading.value = true;
  try {
    const { Graph } = await import("@antv/g6");
    if (my !== token || !el.value) return;
    const options: any = {
      container: el.value,
      autoFit: "view",
      padding: 14,
      animation: false,
      data: {
        nodes: nodes.value,
        edges: edges.value.map((e) => ({ source: e.source, target: e.target })),
      },
      layout: { type: "antv-dagre", rankdir: "LR", nodesep: 14, ranksep: 48 },
      node: {
        style: {
          size: 16,
          fill: (d: any) => d?.data?.color || "#3451b2",
          stroke: "#ffffff",
          lineWidth: 2,
          labelText: (d: any) => d?.data?.label ?? d?.id ?? "",
          labelPlacement: "bottom",
          labelFill: "#334155",
          labelFontSize: 10.5,
          labelBackground: true,
          labelBackgroundFill: "#ffffff",
          labelBackgroundRadius: 3,
          labelPadding: [1, 3],
        },
      },
      edge: {
        style: { stroke: "#94a3b8", lineWidth: 1.2, endArrow: true, endArrowSize: 6 },
      },
      behaviors: ["drag-canvas", "zoom-canvas", "drag-element"],
    };
    const g = new Graph(options);
    if (my !== token) {
      g.destroy();
      return;
    }
    graph = g as unknown as GraphLike;
    await g.render();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    if (my === token) loading.value = false;
  }
}

watch([edges, nodes], () => void renderGraph(), { immediate: true, flush: "post" });
onBeforeUnmount(() => {
  token += 1;
  dispose();
});
</script>

<template>
  <div class="dep-graph">
    <div v-if="!edges.length" class="dep-graph__empty">
      <span class="dep-graph__icon"><el-icon :size="20"><Connection /></el-icon></span>
      <p class="dep-graph__empty-title">当前还没有任务声明前置依赖</p>
      <p class="dep-graph__hint">
        新建任务或在 <code>PATCH /api/v1/tasks/{id}</code> 中设置 <code>depends_on</code> 后，这里会自动用 AntV G6 绘制「前置任务 → 后继任务」的有向关系图；二期会补上关键路径与阻塞链路高亮。
      </p>
    </div>
    <template v-else>
      <div ref="el" class="dep-graph__canvas" role="img" aria-label="任务依赖关系图" />
      <p v-if="loading" class="dep-graph__status">正在加载依赖图…</p>
      <p v-if="error" class="dep-graph__error">依赖图渲染失败：{{ error }}</p>
      <div class="dep-graph__meta">已绘制 {{ nodes.length }} 个任务节点 · {{ edges.length }} 条依赖边（箭头：前置 → 后继）</div>
    </template>
  </div>
</template>

<style scoped>
.dep-graph {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.dep-graph__empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 216px;
  padding: 18px 20px;
  text-align: center;
  border: 1px dashed var(--tc-line);
  border-radius: 12px;
  background: linear-gradient(180deg, #fbfcff 0%, #ffffff 100%);
}

.dep-graph__icon {
  width: 40px;
  height: 40px;
  display: grid;
  place-items: center;
  border-radius: 12px;
  background: var(--tc-primary-soft);
  color: var(--tc-primary);
  margin-bottom: 8px;
}

.dep-graph__empty-title {
  margin: 0 0 4px;
  font-size: 13px;
  font-weight: 600;
  color: var(--tc-text);
}

.dep-graph__hint {
  margin: 0;
  max-width: 420px;
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--tc-faint);
}

.dep-graph__hint code {
  font-family: var(--tc-mono);
  font-size: 10.5px;
  background: #f1f4fa;
  border-radius: 4px;
  padding: 0 4px;
  color: #475569;
}

.dep-graph__canvas {
  width: 100%;
  height: 248px;
  border: 1px solid var(--tc-line-soft);
  border-radius: 12px;
  background: #fcfdff;
  overflow: hidden;
}

.dep-graph__status,
.dep-graph__error {
  margin: 6px 0 0;
  font-size: 11.5px;
  color: var(--tc-faint);
}

.dep-graph__error {
  color: #dc2626;
}

.dep-graph__meta {
  margin-top: 8px;
  padding-top: 9px;
  border-top: 1px dashed var(--tc-line-soft);
  font-size: 11px;
  color: var(--tc-muted);
}

@media (max-width: 768px) {
  .dep-graph__canvas {
    height: 220px;
  }
}
</style>
