<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { ArrowDown, ArrowUp, Operation, Plus, Refresh, Search } from "@element-plus/icons-vue";
import ActionDialog from "../components/ActionDialog.vue";
import EntityDialog from "../components/EntityDialog.vue";
import MainlineSidebar from "../components/MainlineSidebar.vue";
import StatsBar from "../components/StatsBar.vue";
import TaskDrawer from "../components/TaskDrawer.vue";
import TaskFormDialog from "../components/TaskFormDialog.vue";
import TreeNode from "../components/TreeNode.vue";
import { isOwner } from "../lib/rules";
import { useIsMobile } from "../lib/viewport";
import { useTaskStore } from "../stores/task";
import type { ActionDef, TaskNode } from "../types";

const store = useTaskStore();
const route = useRoute();
const router = useRouter();
const isMobile = useIsMobile();

const treeEpoch = ref(0);
const expandedKeys = ref<string[]>([]);
const expandedInitialized = ref(false);

const isOwnerNow = computed(() => isOwner(store.identity));
const visibleTaskCount = computed(() => store.displayTree.reduce((n, ml) => n + ml.stats.total, 0));

/** 手机端筛选区默认折叠，点击「筛选」展开；角标显示已生效的非关键字筛选数量。 */
const filtersOpen = ref(false);
const activeFilterCount = computed(() => {
  const f = store.filters;
  return [f.status !== "all", f.assignee !== "all", f.category !== "all", f.hideDone, f.mainline !== "all"].filter(Boolean).length;
});

function categoryCount(value: string): number {
  return store.summary?.by_category?.find((c) => c.category === value)?.total ?? 0;
}

function containerUids(): string[] {
  return store.taskContainerUids.slice();
}

function keepKnown(uids: string[]): string[] {
  const known = new Set(store.allExpandableUids);
  return Array.from(new Set(uids)).filter((u) => known.has(u));
}

watch(
  () => store.displayTree,
  (nodes) => {
    if (!nodes.length) return;
    if (!expandedInitialized.value) {
      expandedInitialized.value = true;
      expandedKeys.value = containerUids();
      treeEpoch.value += 1;
      return;
    }
    // 数据刷新后保留已展开项（用户展开状态由 onExpand/onCollapse 维护）
    expandedKeys.value = keepKnown(expandedKeys.value);
  },
  // immediate：从其他页面切回任务树时 store 已有数据，需要立即展开主线/里程碑
  { immediate: true },
);

watch(
  () => store.filterActive,
  (active) => {
    if (!expandedInitialized.value) return;
    expandedKeys.value = active ? store.allExpandableUids.slice() : containerUids();
    treeEpoch.value += 1;
  },
);

function onExpand(data: any): void {
  if (!expandedKeys.value.includes(data.uid)) expandedKeys.value = [...expandedKeys.value, data.uid];
}

function onCollapse(data: any): void {
  expandedKeys.value = expandedKeys.value.filter((u) => u !== data.uid);
}

function expandAll(): void {
  expandedKeys.value = store.allExpandableUids.slice();
  treeEpoch.value += 1;
}

function collapseAll(): void {
  expandedKeys.value = containerUids();
  treeEpoch.value += 1;
}

function onSelect(node: any): void {
  if (node?.type === "task") void store.selectTask(node.id);
}

// ------------------------------ 状态流转弹窗 ------------------------------
const actionOpen = ref(false);
const actionTask = ref<TaskNode | null>(null);
const actionDef = ref<ActionDef | null>(null);

function openAction(task: TaskNode, action: ActionDef): void {
  actionTask.value = task;
  actionDef.value = action;
  actionOpen.value = true;
}

function onActionDone(): void {
  ElMessage.success(actionDef.value ? `「${actionDef.value.label}」已生效` : "状态已更新");
}

// ------------------------------ 新建主线 / 里程碑 ------------------------------
const entityOpen = ref(false);
const entityKind = ref<"mainline" | "milestone">("mainline");

function openEntity(kind: "mainline" | "milestone"): void {
  entityKind.value = kind;
  entityOpen.value = true;
}

function onEntityDone(id: string): void {
  const extra: string[] = [];
  if (entityKind.value === "mainline") {
    extra.push(`mainline:${id}`);
    ElMessage.success(`主线已创建：${id}`);
  } else {
    extra.push(`milestone:${id}`);
    for (const ml of store.tree?.mainlines ?? []) extra.push(ml.uid);
    ElMessage.success(`里程碑已创建：${id}`);
  }
  expandedKeys.value = keepKnown([...expandedKeys.value, ...extra]);
  treeEpoch.value += 1;
}

// ------------------------------ 新建任务 ------------------------------
const taskOpen = ref(false);
const presetMilestone = ref("");

function openTaskDialog(): void {
  const ml = store.tree?.mainlines.find((m) => m.id === store.filters.mainline);
  presetMilestone.value = ml?.children[0]?.id || "";
  taskOpen.value = true;
}

function onTaskCreated(taskId: string): void {
  const t = store.tree?.mainlines ?? [];
  const extra: string[] = [];
  for (const ml of t) {
    for (const ms of ml.children) {
      if (ms.children.some((x) => x.id === taskId)) {
        extra.push(ml.uid, ms.uid, `task:${taskId}`);
      }
    }
  }
  expandedKeys.value = keepKnown([...expandedKeys.value, ...extra]);
  treeEpoch.value += 1;
  ElMessage.success(`任务已创建：${taskId}`);
  void store.selectTask(taskId);
}

// ------------------------------ 路由 ?task= 深链 ------------------------------
watch(
  () => route.query.task,
  (task) => {
    if (typeof task === "string" && task && task !== store.selectedId) {
      // 深链打开时展开到该任务所在的容器
      void store.selectTask(task).then(() => {
        const target = store.taskIndex.get(task);
        if (target) {
          expandedKeys.value = keepKnown([...expandedKeys.value, ...(store.tree?.mainlines ?? []).map((m) => m.uid)]);
        }
      });
    }
  },
  { immediate: true },
);

watch(
  () => store.selectedId,
  (id) => {
    if (!id && route.query.task) {
      const query = { ...route.query };
      delete query.task;
      void router.replace({ query });
    }
  },
);

function clearFilters(): void {
  store.filters.keyword = "";
  store.filters.status = "all";
  store.filters.assignee = "all";
  store.filters.category = "all";
  store.filters.hideDone = false;
  store.filters.mainline = "all";
}

function refreshManual(): void {
  void store.refreshAll();
  ElMessage.success("已刷新");
}

onMounted(() => {
  if (!store.tree && !store.loading) void store.bootstrap();
});
</script>

<template>
  <div class="tree-view">
    <StatsBar />

    <div class="workspace">
      <MainlineSidebar />

      <section class="content">
        <div class="tc-card tree-card">
          <div class="tree-toolbar">
            <div class="tree-toolbar__row">
              <div class="tree-toolbar__title">
                <h2>任务树</h2>
                <span class="tree-toolbar__count">{{ visibleTaskCount }} 项任务</span>
                <span class="tree-toolbar__hint">按当前身份 <b>{{ store.identity.id }}</b> 可执行的动作会出现在任务行右侧</span>
              </div>
              <div v-if="isOwnerNow" class="tree-toolbar__actions">
                <el-button size="small" @click="openEntity('mainline')">
                  <el-icon style="margin-right: 4px"><Plus /></el-icon>新建主线
                </el-button>
                <el-button size="small" @click="openEntity('milestone')">
                  <el-icon style="margin-right: 4px"><Plus /></el-icon>新建里程碑
                </el-button>
                <el-button size="small" type="primary" @click="openTaskDialog">
                  <el-icon style="margin-right: 4px"><Plus /></el-icon>新建任务
                </el-button>
              </div>
            </div>

            <div class="tree-toolbar__row tree-toolbar__row--filters">
              <div class="filters">
                <el-input v-model="store.filters.keyword" class="filter-search" placeholder="搜索编号 / 标题 / 类别" clearable>
                  <template #prefix><el-icon><Search /></el-icon></template>
                </el-input>
                <button
                  type="button"
                  class="filter-toggle"
                  :class="{ 'is-active': filtersOpen || activeFilterCount > 0 }"
                  :aria-expanded="filtersOpen"
                  @click="filtersOpen = !filtersOpen"
                >
                  <el-icon :size="14"><Operation /></el-icon>筛选
                  <span v-if="activeFilterCount" class="filter-toggle__badge">{{ activeFilterCount }}</span>
                </button>
                <div v-show="!isMobile || filtersOpen" class="filters-more">
                  <el-select v-model="store.filters.category" class="filter-category" placeholder="类别">
                    <el-option label="全部类别" value="all" />
                    <el-option
                      v-for="c in store.meta?.categories ?? []"
                      :key="c.value"
                      :value="c.value"
                      :label="`${c.label}（${categoryCount(c.value)}）`"
                    />
                  </el-select>
                  <el-select v-model="store.filters.status" class="filter-status" placeholder="状态">
                    <el-option label="全部状态" value="all" />
                    <el-option
                      v-for="s in store.meta?.statuses ?? []"
                      :key="s.value"
                      :value="s.value"
                      :label="`${s.label}（${store.summary?.by_status?.[s.value] ?? 0}）`"
                    />
                  </el-select>
                  <el-select v-model="store.filters.assignee" class="filter-assignee" filterable placeholder="执行体">
                    <el-option label="全部执行体" value="all" />
                    <el-option v-for="a in store.agents" :key="a.id" :value="a.id" :label="`${a.id} · ${a.name}`" />
                  </el-select>
                  <el-checkbox v-model="store.filters.hideDone" class="filter-check">隐藏已完成</el-checkbox>
                  <el-button v-if="store.filterActive || store.filters.mainline !== 'all'" text size="small" type="primary" class="filter-clear" @click="clearFilters">清除筛选</el-button>
                </div>
              </div>
              <div class="view-ops">
                <el-button text size="small" @click="expandAll">
                  <el-icon style="margin-right: 3px"><ArrowDown /></el-icon>展开全部
                </el-button>
                <el-button text size="small" @click="collapseAll">
                  <el-icon style="margin-right: 3px"><ArrowUp /></el-icon>折叠全部
                </el-button>
                <el-button text size="small" :loading="store.refreshing" @click="refreshManual">
                  <el-icon v-if="!store.refreshing" style="margin-right: 3px"><Refresh /></el-icon>刷新
                </el-button>
              </div>
            </div>
          </div>

          <div v-if="store.lastError" class="tree-error">
            <el-alert :title="store.lastError" type="error" :closable="false" show-icon />
          </div>

          <div v-if="store.loading && !store.tree" class="tree-skeleton">
            <el-skeleton :rows="7" animated />
          </div>
          <div v-else-if="!store.displayTree.length" class="tree-empty">
            <template v-if="store.filterActive || store.filters.mainline !== 'all'">
              <p>没有符合筛选条件的任务。</p>
              <el-button size="small" @click="clearFilters">清除筛选</el-button>
            </template>
            <template v-else>
              <p>还没有任务{{ isOwnerNow ? "，从右上角「新建主线 / 里程碑 / 任务」开始。" : "。" }}</p>
            </template>
          </div>
          <el-tree
            v-else
            :key="treeEpoch"
            class="task-tree"
            :data="store.displayTree"
            node-key="uid"
            :indent="isMobile ? 10 : 16"
            :props="{ children: 'children', label: 'name' }"
            :default-expanded-keys="expandedKeys"
            :expand-on-click-node="false"
            @node-expand="onExpand"
            @node-collapse="onCollapse"
          >
            <template #default="{ data }">
              <TreeNode :data="data" @select="onSelect" @action="openAction" />
            </template>
          </el-tree>

          <footer class="tree-legend">
            <span class="legend-title">状态图例</span>
            <span v-for="s in store.meta?.statuses ?? []" :key="s.value" class="legend-item">
              <i :style="{ background: s.color }" />{{ s.label }}
            </span>
            <span class="legend-divider" />
            <span class="legend-title">类别</span>
            <span v-for="c in store.meta?.categories ?? []" :key="c.value" class="legend-item">
              <i class="legend-dot--cat" :style="{ background: c.color }" />{{ c.label }}
            </span>
            <span class="legend-tip">写操作实时进入事件流，其他页面与执行体通过 SSE 即时可见</span>
          </footer>
        </div>
      </section>
    </div>

    <TaskDrawer @action="openAction" />
    <ActionDialog v-model="actionOpen" :task="actionTask" :action="actionDef" @done="onActionDone" />
    <EntityDialog v-model="entityOpen" :kind="entityKind" :preset-mainline-id="store.filters.mainline" @done="onEntityDone" />
    <TaskFormDialog v-model="taskOpen" :preset-milestone-id="presetMilestone" @created="onTaskCreated" />
  </div>
</template>

<style scoped>
.workspace {
  display: flex;
  align-items: flex-start;
  gap: 14px;
}

.content {
  flex: 1;
  min-width: 0;
}

.tree-card {
  padding: 0;
  overflow: hidden;
}

.tree-toolbar {
  padding: 16px 16px 12px;
  border-bottom: 1px solid var(--tc-line-soft);
  background: linear-gradient(180deg, #fbfcff 0%, #ffffff 100%);
}

.tree-toolbar__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.tree-toolbar__row--filters {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed #edf1f7;
}

.tree-toolbar__title {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.tree-toolbar__title h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--tc-ink);
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.tree-toolbar__title h2::before {
  content: "";
  width: 3px;
  height: 15px;
  border-radius: 999px;
  background: linear-gradient(180deg, #3451b2, #8b5cf6);
}

.tree-toolbar__count {
  font-size: 12px;
  font-weight: 600;
  color: var(--tc-primary);
  background: var(--tc-primary-soft);
  border-radius: 6px;
  padding: 2px 8px;
}

.tree-toolbar__hint {
  font-size: 12px;
  color: var(--tc-faint);
}

.tree-toolbar__hint b {
  color: var(--tc-primary);
  font-family: var(--tc-mono);
  font-weight: 600;
}

.tree-toolbar__actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.tree-toolbar__actions .el-button {
  margin-left: 0;
}

.filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.filters-more {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 仅手机端显示：筛选区折叠开关 */
.filter-toggle {
  display: none;
}

.filter-search {
  width: 232px;
}

.filter-status {
  width: 146px;
}

.filter-category {
  width: 136px;
}

.filter-assignee {
  width: 172px;
}

.filter-check {
  margin-right: 0;
}

.view-ops {
  display: flex;
  align-items: center;
  gap: 2px;
}

.view-ops .el-button {
  margin-left: 0;
}

.tree-error {
  padding: 12px 16px 0;
}

.tree-skeleton {
  padding: 22px 20px;
}

.tree-empty {
  padding: 46px 16px 50px;
  text-align: center;
  color: var(--tc-faint);
  font-size: 13px;
}

.tree-empty p {
  margin: 0 0 10px;
}

.task-tree {
  padding: 8px 10px 6px;
}

.task-tree :deep(.el-tree-node__content) {
  height: auto;
  min-height: 32px;
  padding-top: 1px;
  padding-bottom: 1px;
  background: transparent;
  border-radius: 8px;
}

.task-tree :deep(.el-tree-node__content:hover) {
  background: transparent;
}

.task-tree :deep(.el-tree-node:focus > .el-tree-node__content) {
  background: transparent;
}

.task-tree :deep(.el-tree-node__expand-icon) {
  color: #94a3b8;
  font-size: 13px;
  padding: 5px;
}

.task-tree :deep(.el-tree-node__expand-icon.is-leaf) {
  color: transparent;
}

.tree-legend {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 11px 18px 13px;
  border-top: 1px solid var(--tc-line-soft);
  background: #fafbfd;
  font-size: 11.5px;
  color: var(--tc-muted);
}

.legend-title {
  font-weight: 600;
  color: var(--tc-faint);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.legend-item i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.legend-divider {
  width: 1px;
  height: 11px;
  background: var(--tc-line);
}

.legend-item i.legend-dot--cat {
  border-radius: 2px;
}

.legend-tip {
  margin-left: auto;
  color: var(--tc-faint);
}

@media (max-width: 1180px) {
  .workspace {
    flex-direction: column;
  }
  .content {
    width: 100%;
  }
  .legend-tip {
    margin-left: 0;
  }
}

/* 手机（≤ 768px） */
@media (max-width: 768px) {
  .workspace {
    gap: 10px;
  }

  .tree-toolbar {
    padding: 12px 12px 10px;
  }

  .tree-toolbar__row {
    gap: 8px;
  }

  .tree-toolbar__title {
    gap: 6px 8px;
  }

  .tree-toolbar__title h2 {
    font-size: 15.5px;
  }

  .tree-toolbar__hint {
    display: none;
  }

  .tree-toolbar__actions {
    width: 100%;
    gap: 6px;
  }

  .tree-toolbar__actions .el-button {
    flex: 1 1 0;
    padding: 0 6px;
  }

  .tree-toolbar__row--filters {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
    margin-top: 10px;
    padding-top: 10px;
  }

  /* 手机：搜索框 + 筛选折叠按钮；状态 / 执行体 / 隐藏已完成 / 清除 收进可展开区 */
  .filters {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px;
    width: 100%;
  }

  .filter-search {
    width: 100%;
  }

  .filter-search :deep(.el-input__wrapper) {
    height: 36px;
  }

  .filter-toggle {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 36px;
    padding: 0 12px;
    border-radius: 9px;
    border: 1px solid var(--tc-line);
    background: #fff;
    color: var(--tc-muted);
    font: inherit;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
  }

  .filter-toggle.is-active {
    color: var(--tc-primary);
    border-color: #c7d2fe;
    background: var(--tc-primary-soft);
  }

  .filter-toggle__badge {
    display: inline-grid;
    place-items: center;
    min-width: 16px;
    height: 16px;
    padding: 0 4px;
    border-radius: 999px;
    background: var(--tc-primary);
    color: #fff;
    font-size: 10.5px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
  }

  .filters-more {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 8px;
    align-items: center;
    width: 100%;
  }

  .filter-status,
  .filter-category,
  .filter-assignee {
    width: 100%;
  }

  .filter-check {
    margin-right: 0;
    height: 32px;
  }

  .filter-clear {
    justify-self: end;
  }

  .view-ops {
    width: 100%;
    justify-content: space-between;
    gap: 4px;
  }

  .view-ops .el-button {
    flex: 1;
    padding: 0 6px;
  }

  .tree-error {
    padding: 10px 12px 0;
  }

  .task-tree {
    padding: 6px 4px 6px;
  }

  .task-tree :deep(.el-tree-node__content) {
    min-height: 40px;
    padding-top: 2px;
    padding-bottom: 2px;
    border-radius: 10px;
  }

  .task-tree :deep(.el-tree-node__expand-icon) {
    padding: 9px 8px;
    font-size: 14px;
  }

  .tree-legend {
    padding: 10px 12px 12px;
    gap: 6px 10px;
    font-size: 11px;
  }

  .legend-tip {
    display: none;
  }
}
</style>
