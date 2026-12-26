<script setup lang="ts">
import { computed } from "vue";
import { CircleCheck, CircleCheckFilled, Flag, Guide } from "@element-plus/icons-vue";
import StateTag from "./StateTag.vue";
import { useTaskStore } from "../stores/task";
import { actionButtonType, availableActions } from "../lib/rules";
import { initialOf, relTime } from "../lib/format";
import { useIsMobile } from "../lib/viewport";
import type { ActionDef, TaskNode } from "../types";

const props = defineProps<{ data: any }>();
const emit = defineEmits<{ (e: "select", node: any): void; (e: "action", task: TaskNode, action: ActionDef): void }>();

const store = useTaskStore();
const isMobile = useIsMobile();

const actions = computed<ActionDef[]>(() => {
  if (props.data?.type !== "task") return [];
  return availableActions(store.meta, props.data as TaskNode, store.identity);
});
const selected = computed(() => props.data?.type === "task" && store.selectedId === props.data.id);

const AVATAR_COLORS = ["#3451b2", "#0f766e", "#b45309", "#7c3aed", "#be185d", "#0369a1", "#4d7c0f", "#b91c1c"];

function avatarColor(id?: string | null): string {
  if (!id) return "#94a3b8";
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return AVATAR_COLORS[h % AVATAR_COLORS.length];
}

function onSelect(): void {
  if (props.data?.type === "task") emit("select", props.data);
}

function countChips(counts: Record<string, number>): { key: string; label: string; n: number }[] {
  const defs: { key: string; label: string }[] = [
    { key: "started", label: "进行中" },
    { key: "review", label: "待验收" },
    { key: "blocked", label: "阻塞" },
    { key: "done", label: "完成" },
    { key: "todo", label: "待开始" },
  ];
  return defs.filter((d) => (counts?.[d.key] || 0) > 0).map((d) => ({ ...d, n: counts[d.key] }));
}
</script>

<template>
  <!-- 主线 -->
  <div v-if="data.type === 'mainline'" class="tnode tnode--mainline">
    <span class="tnode__glyph tnode__glyph--mainline" :style="{ background: `${data.color}18`, color: data.color }">
      <el-icon :size="15"><Flag /></el-icon>
    </span>
    <span class="tnode__title tnode__title--lg" :title="data.name">{{ data.name }}</span>
    <span class="tnode__id">{{ data.id }}</span>
    <span class="tnode__meta tnode__meta--hide-sm">{{ data.stats.total }} 项任务</span>
    <span class="tnode__chips tnode__chips--hide-sm">
      <span v-for="c in countChips(data.stats.counts)" :key="c.key" class="count-chip" :class="`count-chip--${c.key}`">
        {{ c.label }} {{ c.n }}
      </span>
    </span>
    <span class="tnode__spacer" />
    <span class="tnode__progress">
      <span class="mini-progress"><i class="mini-progress__bar" :style="{ width: `${data.progress}%`, background: data.color }" /></span>
      <span class="tnode__pct">{{ data.progress }}%</span>
    </span>
  </div>

  <!-- 里程碑 -->
  <div v-else-if="data.type === 'milestone'" class="tnode tnode--milestone">
    <span class="tnode__glyph tnode__glyph--milestone">
      <el-icon :size="14"><Guide /></el-icon>
    </span>
    <span class="tnode__title" :title="data.name">{{ data.name }}</span>
    <span class="tnode__id">{{ data.id }}</span>
    <span class="tnode__meta tnode__meta--hide-sm">{{ data.stats.total }} 项任务</span>
    <span class="tnode__chips tnode__chips--hide-md">
      <span v-for="c in countChips(data.stats.counts)" :key="c.key" class="count-chip" :class="`count-chip--${c.key}`">
        {{ c.label }} {{ c.n }}
      </span>
    </span>
    <span class="tnode__spacer" />
    <span class="tnode__progress">
      <span class="mini-progress"><i class="mini-progress__bar" :style="{ width: `${data.progress}%`, background: '#3451b2' }" /></span>
      <span class="tnode__pct">{{ data.progress }}%</span>
    </span>
  </div>

  <!-- 任务 -->
  <div
    v-else-if="data.type === 'task'"
    class="tnode tnode--task"
    :class="{ 'is-selected': selected, 'has-actions': actions.length > 0 }"
    role="button"
    tabindex="0"
    @click="onSelect"
    @keydown.enter="onSelect"
  >
    <span class="tnode__code">{{ data.id }}</span>
    <StateTag :status="data.status" :label="data.status_label" :color="data.status_color" />
    <span
      v-if="data.category_label"
      class="cat-tag"
      :style="{ color: data.category_color, background: `${data.category_color}12`, borderColor: `${data.category_color}33` }"
      :title="`${data.category_label}：${data.category_desc || ''}`"
    >{{ data.category_label }}</span>
    <el-tooltip :content="data.title" placement="top" :show-after="450" :disabled="isMobile || data.title.length < 34">
      <span class="tnode__title" :class="{ 'is-done': data.status === 'done' || data.status === 'cancelled' }">{{ data.title }}</span>
    </el-tooltip>
    <span v-if="data.priority === 'P0' || data.priority === 'P1'" class="prio-tag" :style="{ color: data.priority_color, background: `${data.priority_color}14`, borderColor: `${data.priority_color}33` }">{{ data.priority }}</span>
    <span v-if="data.depends_on?.length" class="tnode__dep" :title="`依赖：${data.depends_on.join('、')}`">依赖 {{ data.depends_on.length }}</span>

    <span class="tnode__person" :title="`负责人：${data.assignee_name || '未指派'}`">
      <span class="avatar" :style="{ background: avatarColor(data.assignee) }">{{ initialOf(data.assignee) }}</span>
      <span class="tnode__person-name">{{ data.assignee || "未指派" }}</span>
    </span>

    <span v-if="data.subtask_total" class="tnode__subs" :title="`验收项 ${data.subtask_done}/${data.subtask_total}`">
      <el-icon :size="13"><CircleCheck /></el-icon>{{ data.subtask_done }}/{{ data.subtask_total }}
    </span>
    <span class="tnode__progress">
      <span class="mini-progress"><i class="mini-progress__bar" :style="{ width: `${data.progress}%`, background: data.status_color }" /></span>
      <span class="tnode__pct">{{ data.progress }}%</span>
    </span>
    <span class="tnode__time tnode__time--hide-md" :title="`更新于 ${data.updated_at}`">{{ relTime(data.updated_at) }}</span>

    <span class="tnode__actions" @click.stop>
      <el-button
        v-for="a in actions.slice(0, 2)"
        :key="a.verb"
        size="small"
        plain
        :type="actionButtonType(a)"
        @click="emit('action', data, a)"
      >
        {{ a.label }}
      </el-button>
    </span>
  </div>

  <!-- 验收项 -->
  <div v-else-if="data.type === 'subtask'" class="tnode tnode--subtask">
    <el-icon :size="15" class="sub-icon" :class="{ 'is-done': data.done }">
      <CircleCheckFilled v-if="data.done" />
      <CircleCheck v-else />
    </el-icon>
    <span class="tnode__sub-id">{{ data.id }}</span>
    <span class="tnode__title tnode__title--sub" :class="{ 'is-done': data.done }">{{ data.title }}</span>
    <span v-if="data.evidence" class="tnode__evidence" :title="data.evidence">{{ data.evidence }}</span>
    <span v-if="data.done" class="tnode__sub-meta">{{ data.done_by }} · {{ relTime(data.done_at) }}</span>
  </div>
</template>

<style scoped>
.tnode {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
  padding: 4px 8px 4px 2px;
  border-radius: 8px;
  transition: background 0.15s;
}

.tnode--mainline {
  min-height: 38px;
  padding-top: 5px;
  padding-bottom: 5px;
}

.tnode--milestone {
  min-height: 34px;
}

.tnode--task {
  min-height: 40px;
  padding: 3px 8px 3px 2px;
  cursor: pointer;
}

.tnode--task:hover {
  background: #f5f7fc;
}

.tnode--task.is-selected {
  background: #edf1ff;
  box-shadow: inset 2px 0 0 var(--tc-primary);
}

.tnode--subtask {
  min-height: 30px;
  gap: 6px;
}

.tnode__glyph {
  width: 24px;
  height: 24px;
  border-radius: 7px;
  display: grid;
  place-items: center;
  flex: none;
}

.tnode__glyph--milestone {
  background: #eef2ff;
  color: #3451b2;
}

.tnode__id {
  font-family: var(--tc-mono);
  font-size: 11px;
  color: var(--tc-faint);
  flex: none;
}

.tnode__code {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 64px;
  height: 22px;
  padding: 0 7px;
  border-radius: 6px;
  background: #f1f4fa;
  border: 1px solid #e2e8f2;
  color: #334155;
  font-family: var(--tc-mono);
  font-size: 11.5px;
  font-weight: 600;
  flex: none;
}

.tnode__title {
  font-size: 13px;
  color: var(--tc-text);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 60px;
}

.tnode--task .tnode__title {
  flex: 0 1 auto;
}

.tnode__title--lg {
  font-size: 14px;
  font-weight: 650;
  color: var(--tc-ink);
  flex: none;
  max-width: 42%;
}

.tnode__title.is-done {
  color: var(--tc-faint);
  text-decoration: line-through;
  text-decoration-color: #cbd5e1;
}

.tnode__title--sub {
  flex: 1;
  font-weight: 400;
  font-size: 12.5px;
}

.tnode__meta {
  font-size: 12px;
  color: var(--tc-muted);
  flex: none;
  white-space: nowrap;
}

.tnode__spacer {
  flex: 1;
  min-width: 8px;
}

.tnode__chips {
  display: inline-flex;
  gap: 4px;
  flex: none;
  flex-wrap: nowrap;
}

.count-chip {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6px;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 600;
  background: #f1f4fa;
  color: #64748b;
  white-space: nowrap;
}

.count-chip--started {
  background: #e8f0fe;
  color: #2563eb;
}
.count-chip--review {
  background: #fff4e5;
  color: #b45309;
}
.count-chip--blocked {
  background: #feeceb;
  color: #dc2626;
}
.count-chip--done {
  background: #e9f9ef;
  color: #15803d;
}

.tnode__progress {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: none;
  width: 96px;
  justify-content: flex-end;
}

.tnode__progress .mini-progress {
  flex: 1;
  max-width: 62px;
  min-width: 34px;
}

.tnode__pct {
  font-size: 11.5px;
  color: var(--tc-muted);
  font-variant-numeric: tabular-nums;
  width: 30px;
  text-align: right;
  flex: none;
}

.tnode__dep {
  flex: none;
  font-size: 10.5px;
  color: #7c3aed;
  background: #f3efff;
  border-radius: 5px;
  padding: 0 5px;
  height: 18px;
  display: inline-flex;
  align-items: center;
  white-space: nowrap;
}

.cat-tag {
  flex: none;
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid transparent;
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.01em;
  white-space: nowrap;
}

.tnode__person {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: none;
  max-width: 112px;
}

.avatar {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  color: #fff;
  font-size: 10.5px;
  font-weight: 700;
  display: inline-grid;
  place-items: center;
  flex: none;
}

.tnode__person-name {
  font-size: 12px;
  color: var(--tc-muted);
  font-family: var(--tc-mono);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tnode__subs {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 11.5px;
  color: #15803d;
  font-weight: 600;
  flex: none;
  font-variant-numeric: tabular-nums;
}

.tnode__time {
  font-size: 11.5px;
  color: var(--tc-faint);
  flex: none;
  width: 62px;
  text-align: right;
  white-space: nowrap;
}

.tnode__actions {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: none;
}

.tnode__actions .el-button {
  margin-left: 0;
}

.tnode--task .tnode__actions:empty {
  display: none;
}

.sub-icon {
  color: #cbd5e1;
  flex: none;
}

.sub-icon.is-done {
  color: #16a34a;
}

.tnode__sub-id {
  font-family: var(--tc-mono);
  font-size: 11px;
  color: var(--tc-faint);
  width: 76px;
  flex: none;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tnode__evidence {
  font-size: 11.5px;
  color: var(--tc-muted);
  background: #f8fafc;
  border: 1px solid #eef2f7;
  border-radius: 5px;
  padding: 1px 6px;
  max-width: 300px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 0 1 auto;
}

.tnode__sub-meta {
  font-size: 11px;
  color: var(--tc-faint);
  flex: none;
  white-space: nowrap;
}

@media (max-width: 1320px) {
  .tnode__meta--hide-lg,
  .tnode__chips--hide-lg {
    display: none;
  }
  .tnode__time--hide-md,
  .tnode__chips--hide-md {
    display: none;
  }
}

@media (max-width: 1040px) {
  .tnode__meta--hide-sm {
    display: none;
  }
  .tnode__person-name {
    display: none;
  }
  .tnode__progress {
    width: 64px;
  }
  .tnode__evidence {
    display: none;
  }
}

/* 手机（≤ 768px）：任务行改为网格（编号 / 状态 / 标题；负责人 / 验收项 / 进度；操作按钮整行），避免横向溢出 */
@media (max-width: 768px) {
  .tnode {
    gap: 6px;
  }

  .tnode--mainline {
    min-height: 44px;
    padding: 5px 6px 5px 2px;
    gap: 7px;
  }

  .tnode--milestone {
    min-height: 38px;
    padding: 4px 6px 4px 2px;
    gap: 7px;
  }

  .tnode--mainline .tnode__id,
  .tnode--milestone .tnode__id {
    display: none;
  }

  /* 计数胶囊在手机上收进主线卡片 / 指标卡，树行只保留进度 */
  .tnode--mainline .tnode__chips,
  .tnode--milestone .tnode__chips {
    display: none;
  }

  .tnode--mainline .tnode__progress,
  .tnode--milestone .tnode__progress {
    width: 78px;
  }

  .tnode--mainline .tnode__progress .mini-progress,
  .tnode--milestone .tnode__progress .mini-progress {
    max-width: 44px;
  }

  .tnode__title--lg {
    flex: 1 1 auto;
    max-width: none;
    min-width: 0;
    font-size: 13.5px;
  }

  .tnode--milestone .tnode__title {
    flex: 1 1 auto;
    min-width: 0;
    font-size: 13px;
  }

  .tnode--task {
    display: grid;
    grid-template-columns: auto auto auto minmax(0, 1fr);
    grid-template-areas:
      "code state cat title"
      "person subs subs progress";
    align-items: center;
    gap: 7px;
    min-height: 0;
    padding: 9px 6px 9px 2px;
    border-radius: 10px;
  }

  .tnode--task.has-actions {
    grid-template-areas:
      "code state cat title"
      "person subs subs progress"
      "actions actions actions actions";
  }

  .tnode--task > .tnode__code {
    grid-area: code;
    min-width: 54px;
    height: 23px;
    padding: 0 5px;
    font-size: 11px;
  }

  .tnode--task > .state-tag {
    grid-area: state;
  }

  .tnode--task > .cat-tag {
    grid-area: cat;
    height: 20px;
    padding: 0 5px;
    font-size: 10px;
  }

  .tnode--task > .tnode__title {
    grid-area: title;
    min-width: 0;
    font-size: 13.5px;
    line-height: 1.45;
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    word-break: break-word;
  }

  .tnode--task > .prio-tag,
  .tnode--task > .tnode__dep,
  .tnode--task > .tnode__time {
    display: none;
  }

  .tnode--task > .tnode__person {
    grid-area: person;
    max-width: 118px;
  }

  .tnode--task .tnode__person-name {
    display: inline;
    font-size: 11.5px;
  }

  .tnode--task > .tnode__subs {
    grid-area: subs;
    justify-self: start;
  }

  .tnode--task > .tnode__progress {
    grid-area: progress;
    justify-self: end;
    width: 104px;
  }

  .tnode--task > .tnode__progress .mini-progress {
    max-width: 60px;
  }

  .tnode--task > .tnode__actions {
    display: none;
  }

  .tnode--task.has-actions > .tnode__actions {
    grid-area: actions;
    display: flex;
    width: 100%;
    gap: 6px;
  }

  .tnode--task > .tnode__actions .el-button {
    flex: 1;
    margin-left: 0;
  }

  .tnode--subtask {
    min-height: 36px;
    padding: 4px 6px 4px 2px;
  }

  .tnode__sub-id {
    width: auto;
    max-width: 68px;
    font-size: 10.5px;
  }

  .tnode__title--sub {
    font-size: 12.5px;
    line-height: 1.5;
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    word-break: break-word;
  }
}
</style>
