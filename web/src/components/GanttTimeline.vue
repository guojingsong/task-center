<script setup lang="ts">
/**
 * 里程碑节奏甘特（自绘 HTML 时间条）。
 * 以任务的 创建 → 开始 → 提交验收 → 验收通过 → 完成 时间戳绘制分段条；
 * 未结束的任务把当前时刻作为右端点，并用斜纹标识为「进行中」。
 * 说明：AntV G2 5 的 interval 仅支持 band 轴、不支持时间区间，因此甘特自绘；统计图仍使用 G2。
 */
import { computed } from "vue";
import { useTaskStore } from "../stores/task";
import { fmtDateTime, toDate } from "../lib/format";
import type { TaskNode } from "../types";

const store = useTaskStore();

type SegKind = "wait" | "work" | "review" | "done" | "cancelled";

interface Seg {
  kind: SegKind;
  left: number;
  width: number;
  open: boolean;
  label: string;
}

interface Row {
  task: TaskNode;
  segs: Seg[];
  dot: number | null;
  hover: string;
}

interface Group {
  id: string;
  name: string;
  color: string;
  rows: Row[];
}

interface Model {
  groups: Group[];
  ticks: { left: number; label: string }[];
  nowLeft: number | null;
  empty: boolean;
}

const SPAN_MIN_MS = 60 * 60 * 1000;

function ms(value?: string | null): number | null {
  const d = toDate(value);
  return d ? d.getTime() : null;
}

function pad(n: number): string {
  return n < 10 ? `0${n}` : `${n}`;
}

function axisLabel(t: number, span: number): string {
  const d = new Date(t);
  const day = `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const clock = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (span > 3 * 86400 * 1000) return day;
  if (span > 12 * 3600 * 1000) return `${day} ${clock}`;
  return clock;
}

const model = computed<Model>(() => {
  const now = Date.now();
  const source = store.allTasks;
  if (!source.length) return { groups: [], ticks: [], nowLeft: null, empty: true };

  let min = Infinity;
  let max = -Infinity;
  for (const t of source) {
    for (const v of [t.created_at, t.started_at, t.submitted_at, t.accepted_at, t.done_at, t.updated_at]) {
      const x = ms(v);
      if (x !== null) {
        if (x < min) min = x;
        if (x > max) max = x;
      }
    }
    if (["started", "blocked", "review"].includes(t.status)) {
      if (now > max) max = now;
    }
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) return { groups: [], ticks: [], nowLeft: null, empty: true };
  if (max - min < SPAN_MIN_MS) max = min + SPAN_MIN_MS;
  // 右侧不留余量：最后一个刻度即「最新时间 / 当前时刻」，避免出现未来时间刻度
  const padMs = (max - min) * 0.03;
  const lo = min - padMs;
  const hi = max;
  const span = hi - lo;
  const left = (x: number): number => Math.min(99, Math.max(0, ((x - lo) / span) * 100));

  function seg(kind: SegKind, a: number | null, b: number | null, open: boolean, label: string): Seg | null {
    if (a === null || b === null || b <= a) return null;
    const l = left(a);
    const r = left(b);
    return { kind, left: l, width: Math.max(r - l, 0.5), open, label };
  }

  const groups: Group[] = [];
  for (const ml of store.tree?.mainlines ?? []) {
    const tasks = ml.children.flatMap((m) => m.children);
    if (!tasks.length) continue;
    const sorted = tasks.slice().sort((a, b) => {
      const ka = ms(a.started_at) ?? ms(a.created_at) ?? 0;
      const kb = ms(b.started_at) ?? ms(b.created_at) ?? 0;
      return ka - kb || a.id.localeCompare(b.id);
    });
    const rows: Row[] = sorted.map((t) => {
      const created = ms(t.created_at);
      const started = ms(t.started_at);
      const submitted = ms(t.submitted_at);
      const accepted = ms(t.accepted_at);
      const done = ms(t.done_at);
      const segs: Seg[] = [];
      let dot: number | null = null;
      let hover = `${t.id} · ${t.title}\n创建 ${fmtDateTime(t.created_at)}`;
      if (t.status === "cancelled") {
        const end = done ?? ms(t.updated_at) ?? created;
        const s = seg("cancelled", created, end, false, "已取消");
        if (s) segs.push(s);
        hover += `\n已取消 ${fmtDateTime(t.done_at || t.updated_at)}`;
      } else {
        if (started !== null) {
          const s = seg("wait", created, started, false, "等待开始");
          if (s) segs.push(s);
        }
        const workEnd = submitted ?? done ?? (["started", "blocked"].includes(t.status) ? now : null);
        if (started !== null && workEnd !== null) {
          const open = submitted === null && done === null;
          const s = seg("work", started, workEnd, open, open ? "执行中" : "执行");
          if (s) segs.push(s);
        }
        if (submitted !== null) {
          const rvEnd = accepted ?? done ?? (t.status === "review" ? now : ms(t.updated_at) ?? now);
          const open = t.status === "review";
          const s = seg("review", submitted, rvEnd, open, open ? "待验收中" : "待验收 / 已退回");
          if (s) segs.push(s);
        }
        if (accepted !== null && done !== null) {
          const s = seg("done", accepted, done, false, "验收通过 → 完成");
          if (s) segs.push(s);
        }
        if (started === null && created !== null) dot = left(created);
        if (t.started_at) hover += `\n开始 ${fmtDateTime(t.started_at)}`;
        if (t.submitted_at) hover += `\n提交验收 ${fmtDateTime(t.submitted_at)}`;
        if (t.accepted_at) hover += `\n验收通过 ${fmtDateTime(t.accepted_at)}`;
        if (t.done_at) hover += `\n完成 ${fmtDateTime(t.done_at)}`;
        if (["started", "blocked", "review"].includes(t.status)) hover += "\n（未结束，按当前时刻绘制）";
      }
      return { task: t, segs, dot, hover };
    });
    groups.push({ id: ml.id, name: ml.name, color: ml.color, rows });
  }

  const tickCount = 5;
  const ticks: { left: number; label: string }[] = [];
  for (let i = 0; i < tickCount; i += 1) {
    const x = lo + (span * i) / (tickCount - 1);
    ticks.push({ left: (i / (tickCount - 1)) * 100, label: axisLabel(x, span) });
  }
  const nowLeft = now >= lo && now <= hi ? left(now) : null;
  return { groups, ticks, nowLeft, empty: false };
});

const totalTasks = computed(() => model.value.groups.reduce((n, g) => n + g.rows.length, 0));

function onSelect(task: TaskNode): void {
  void store.selectTask(task.id);
}
</script>

<template>
  <div class="gantt">
    <div v-if="model.empty" class="gantt__empty">暂无任务数据，创建任务后将在此显示时间线。</div>
    <template v-else>
      <div class="gantt__scroll">
        <div class="gantt__axis">
          <div class="gantt__axis-label">任务 · {{ totalTasks }} 项</div>
          <div class="gantt__axis-track">
            <span v-for="(tk, i) in model.ticks" :key="i" class="gantt__tick" :class="{ 'is-edge-l': i === 0, 'is-edge-r': i === model.ticks.length - 1, 'is-mid': i > 0 && i < model.ticks.length - 1 }" :style="{ left: `${tk.left}%` }">
              {{ tk.label }}
            </span>
          </div>
        </div>

        <div v-for="g in model.groups" :key="g.id" class="gantt__group">
          <div class="gantt__group-head">
            <i class="gantt__group-dot" :style="{ background: g.color }" />
            <span class="gantt__group-name">{{ g.name }}</span>
            <span class="gantt__group-count">{{ g.rows.length }} 项</span>
          </div>
          <div
            v-for="r in g.rows"
            :key="r.task.id"
            class="gantt__row"
            :class="{ 'is-selected': store.selectedId === r.task.id }"
            :title="r.hover"
            role="button"
            tabindex="0"
            @click="onSelect(r.task)"
            @keydown.enter="onSelect(r.task)"
          >
            <div class="gantt__label">
              <i class="gantt__cat" :style="{ background: r.task.category_color || '#3451b2' }" />
              <span class="gantt__id">{{ r.task.id }}</span>
              <span class="gantt__title">{{ r.task.title }}</span>
            </div>
            <div class="gantt__track">
              <span v-if="model.nowLeft !== null" class="gantt__now-line" :style="{ left: `${model.nowLeft}%` }" />
              <i
                v-for="(s, i) in r.segs"
                :key="i"
                class="gantt__bar"
                :class="[`gantt__bar--${s.kind}`, { 'is-open': s.open }]"
                :style="{ left: `${s.left}%`, width: `${s.width}%` }"
              />
              <i v-if="r.dot !== null" class="gantt__dot" :style="{ left: `${r.dot}%` }" />
            </div>
          </div>
        </div>
      </div>

      <footer class="gantt__legend">
        <span class="gantt__legend-item"><i class="gantt__swatch gantt__swatch--wait" />等待开始</span>
        <span class="gantt__legend-item"><i class="gantt__swatch gantt__swatch--work" />执行</span>
        <span class="gantt__legend-item"><i class="gantt__swatch gantt__swatch--review" />待验收 / 已退回</span>
        <span class="gantt__legend-item"><i class="gantt__swatch gantt__swatch--done" />验收通过 → 完成</span>
        <span class="gantt__legend-item"><i class="gantt__swatch gantt__swatch--cancelled" />已取消</span>
        <span class="gantt__legend-item"><i class="gantt__swatch gantt__swatch--dot" />待开始（创建时点）</span>
        <span v-if="model.nowLeft !== null" class="gantt__legend-item"><i class="gantt__swatch gantt__swatch--now" />当前时刻</span>
        <span class="gantt__legend-tip">点击任意一行打开任务详情</span>
      </footer>
    </template>
  </div>
</template>

<style scoped>
.gantt {
  --label-w: 248px;
  --row-h: 30px;
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.gantt__empty {
  padding: 36px 12px;
  text-align: center;
  color: var(--tc-faint);
  font-size: 12.5px;
}

.gantt__scroll {
  overflow-x: auto;
  overflow-y: hidden;
  padding-bottom: 2px;
}

.gantt__axis,
.gantt__row {
  display: grid;
  grid-template-columns: var(--label-w) minmax(0, 1fr);
  align-items: center;
  min-width: 560px;
}

.gantt__axis {
  height: 26px;
  border-bottom: 1px solid var(--tc-line-soft);
  margin-bottom: 4px;
}

.gantt__axis-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--tc-faint);
  padding-left: 2px;
}

.gantt__axis-track {
  position: relative;
  height: 100%;
}

.gantt__tick {
  position: absolute;
  bottom: 5px;
  transform: translateX(-50%);
  font-size: 10.5px;
  color: var(--tc-faint);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.gantt__tick.is-edge-l {
  transform: none;
}

.gantt__tick.is-edge-r {
  transform: translateX(-100%);
}

.gantt__now-flag {
  display: none;
}

.gantt__group + .gantt__group {
  margin-top: 8px;
}

.gantt__group-head {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  min-width: 560px;
  padding: 0 2px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--tc-text);
  background: #f8fafc;
  border-radius: 6px;
}

.gantt__group-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-left: 6px;
  flex: none;
}

.gantt__group-count {
  font-weight: 500;
  color: var(--tc-faint);
  font-size: 11px;
}

.gantt__row {
  height: var(--row-h);
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.12s;
}

.gantt__row:hover {
  background: #f5f7fc;
}

.gantt__row.is-selected {
  background: #edf1ff;
}

.gantt__label {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 0 8px 0 2px;
}

.gantt__cat {
  width: 3px;
  height: 14px;
  border-radius: 2px;
  flex: none;
}

.gantt__id {
  font-family: var(--tc-mono);
  font-size: 10.5px;
  font-weight: 600;
  color: #475569;
  background: #f1f4fa;
  border: 1px solid #e2e8f2;
  border-radius: 4px;
  padding: 0 5px;
  line-height: 17px;
  flex: none;
}

.gantt__title {
  font-size: 12px;
  color: var(--tc-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

.gantt__track {
  position: relative;
  height: 100%;
  margin-right: 4px;
}

.gantt__track::before {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  top: 50%;
  height: 1px;
  background: #f1f4f9;
}

.gantt__now-line {
  position: absolute;
  top: 2px;
  bottom: 2px;
  width: 0;
  border-left: 1px dashed rgba(220, 38, 38, 0.45);
  z-index: 1;
  pointer-events: none;
}

.gantt__bar {
  position: absolute;
  top: 50%;
  height: 12px;
  margin-top: -6px;
  border-radius: 4px;
  z-index: 2;
  min-width: 3px;
  background: var(--bar-bg, linear-gradient(#cbd5e1, #cbd5e1));
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.12);
}

.gantt__bar--wait {
  --bar-bg: linear-gradient(#cbd5e1, #cbd5e1);
}

.gantt__bar--work {
  --bar-bg: linear-gradient(180deg, #4c6ef5 0%, #3b5ccc 100%);
}

.gantt__bar--review {
  --bar-bg: linear-gradient(180deg, #fbbf24 0%, #f59e0b 100%);
}

.gantt__bar--done {
  --bar-bg: linear-gradient(180deg, #34d399 0%, #16a34a 100%);
}

.gantt__bar--cancelled {
  --bar-bg: repeating-linear-gradient(135deg, #cbd5e1 0 4px, #e2e8f0 4px 8px);
}

/* 进行中的段：在底色之上叠加斜纹 */
.gantt__bar.is-open {
  background: repeating-linear-gradient(135deg, rgba(255, 255, 255, 0.38) 0 4px, rgba(255, 255, 255, 0) 4px 8px), var(--bar-bg);
  box-shadow: none;
}

.gantt__dot {
  position: absolute;
  top: 50%;
  width: 8px;
  height: 8px;
  margin: -4px 0 0 -4px;
  border-radius: 50%;
  background: #fff;
  border: 2px solid #94a3b8;
  z-index: 2;
  box-sizing: border-box;
}

.gantt__legend {
  display: flex;
  align-items: center;
  gap: 6px 14px;
  flex-wrap: wrap;
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed var(--tc-line-soft);
  font-size: 11px;
  color: var(--tc-muted);
}

.gantt__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.gantt__swatch {
  display: inline-block;
  width: 16px;
  height: 8px;
  border-radius: 3px;
  flex: none;
}

.gantt__swatch--wait {
  background: #cbd5e1;
}
.gantt__swatch--work {
  background: #3b5ccc;
}
.gantt__swatch--review {
  background: #f59e0b;
}
.gantt__swatch--done {
  background: #16a34a;
}
.gantt__swatch--cancelled {
  background: repeating-linear-gradient(135deg, #cbd5e1 0 3px, #e2e8f0 3px 6px);
}
.gantt__swatch--dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #fff;
  border: 2px solid #94a3b8;
  box-sizing: border-box;
  margin: 0 4px;
}

.gantt__swatch--now {
  width: 0;
  height: 12px;
  border-left: 1px dashed #dc2626;
  border-radius: 0;
  margin: 0 4px;
}

.gantt__legend-tip {
  margin-left: auto;
  color: var(--tc-faint);
}

@media (max-width: 768px) {
  .gantt {
    --label-w: 132px;
    --row-h: 32px;
  }

  .gantt__title {
    display: none;
  }

  .gantt__axis,
  .gantt__row,
  .gantt__group-head {
    min-width: 0;
  }

  .gantt__tick.is-mid {
    display: none;
  }

  .gantt__now-flag {
    display: none;
  }

  .gantt__legend {
    gap: 6px 10px;
    font-size: 10.5px;
  }

  .gantt__legend-tip {
    display: none;
  }
}
</style>
