<script setup lang="ts">
import { computed, ref } from "vue";
import { Flag, WarningFilled } from "@element-plus/icons-vue";
import { useTaskStore } from "../stores/task";

const store = useTaskStore();
const mainlines = computed(() => store.tree?.mainlines ?? []);
const risks = computed(() => store.summary?.risks ?? []);
/** 手机端风险提示默认只显示前两条，可展开全部。 */
const risksExpanded = ref(false);

function selectMainline(id: string): void {
  store.filters.mainline = id;
}
</script>

<template>
  <aside class="sidebar">
    <div class="tc-card side-card">
      <div class="side-card__head card-head">
        <h3 class="card-title"><el-icon><Flag /></el-icon>主线</h3>
        <span class="card-sub">{{ mainlines.length }} 条</span>
      </div>
      <div class="ml-list">
        <button class="ml-item" :class="{ 'is-active': store.filters.mainline === 'all' }" @click="selectMainline('all')">
          <span class="ml-item__dot ml-item__dot--all" />
          <span class="ml-item__main">
            <span class="ml-item__row">
              <span class="ml-item__name">全部主线</span>
              <span class="ml-item__count">{{ store.summary?.totals.tasks ?? 0 }}</span>
            </span>
            <span class="ml-item__meta">跨主线查看全部任务</span>
          </span>
        </button>
        <button
          v-for="ml in mainlines"
          :key="ml.id"
          class="ml-item"
          :class="{ 'is-active': store.filters.mainline === ml.id }"
          @click="selectMainline(ml.id)"
        >
          <span class="ml-item__dot" :style="{ background: ml.color }" />
          <span class="ml-item__main">
            <span class="ml-item__row">
              <span class="ml-item__name">{{ ml.name }}</span>
              <span class="ml-item__count">{{ ml.stats.total }}</span>
            </span>
            <span class="ml-item__meta">{{ ml.id }} · 进度 {{ ml.progress }}%</span>
            <span class="ml-item__bar"><i :style="{ width: `${ml.progress}%`, background: ml.color }" /></span>
            <span class="ml-item__chips">
              <span v-if="!ml.stats.total" class="chip">暂无任务</span>
              <span v-if="ml.stats.counts.started" class="chip chip--started">进行中 {{ ml.stats.counts.started }}</span>
              <span v-if="ml.stats.counts.review" class="chip chip--review">待验收 {{ ml.stats.counts.review }}</span>
              <span v-if="ml.stats.counts.blocked" class="chip chip--blocked">阻塞 {{ ml.stats.counts.blocked }}</span>
              <span v-if="ml.stats.counts.done" class="chip chip--done">完成 {{ ml.stats.counts.done }}</span>
            </span>
          </span>
        </button>
      </div>
    </div>

    <div class="tc-card side-card">
      <div class="side-card__head card-head">
        <h3 class="card-title"><el-icon><WarningFilled /></el-icon>风险提示</h3>
        <span class="card-sub">{{ risks.length }} 项</span>
      </div>
      <div v-if="!risks.length" class="empty-hint">当前没有阻塞、超时无进展、待验收老化、负责人离线占卡或超期</div>
      <template v-else>
        <div class="risk-list" :class="{ 'is-expanded': risksExpanded }">
          <button
            v-for="r in risks"
            :key="r.code + r.task_id"
            class="risk-item"
            :class="`risk-item--${r.level}`"
            @click="store.selectTask(r.task_id)"
          >
            <span class="risk-item__dot" />
            <span class="risk-item__body">
              <span class="risk-item__title"><span class="mono">{{ r.task_id }}</span> {{ r.message }}</span>
              <span class="risk-item__meta">
                {{ r.title }}<template v-if="r.age_hours !== null && r.age_hours !== undefined"> · 已持续 {{ r.age_hours }} 小时</template>
              </span>
            </span>
          </button>
        </div>
        <button v-if="risks.length > 2" type="button" class="risk-more" :aria-expanded="risksExpanded" @click="risksExpanded = !risksExpanded">
          {{ risksExpanded ? "收起风险" : `查看全部 ${risks.length} 项` }}
        </button>
      </template>
    </div>
  </aside>
</template>

<style scoped>
.sidebar {
  width: 284px;
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.side-card {
  padding: 14px 12px 12px;
}

.side-card__head {
  padding: 0 4px 10px;
}

.side-card .card-title .el-icon {
  color: var(--tc-muted);
  font-size: 15px;
}

.ml-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ml-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  padding: 10px 10px 10px 9px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: inherit;
  font: inherit;
  transition: background 0.15s, border-color 0.15s;
}

.ml-item:hover {
  background: #f6f8fc;
}

.ml-item.is-active {
  background: var(--tc-primary-soft);
  border-color: #cfd9ff;
}

.ml-item__dot {
  width: 9px;
  height: 9px;
  border-radius: 3px;
  margin-top: 5px;
  flex: none;
}

.ml-item__dot--all {
  background: linear-gradient(135deg, #3451b2, #8b5cf6);
}

.ml-item__main {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ml-item__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ml-item__name {
  font-size: 13px;
  font-weight: 600;
  color: var(--tc-ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ml-item.is-active .ml-item__name {
  color: var(--tc-primary);
}

.ml-item__count {
  flex: none;
  min-width: 22px;
  height: 19px;
  padding: 0 6px;
  border-radius: 999px;
  background: #eef2f7;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
  display: inline-grid;
  place-items: center;
  font-variant-numeric: tabular-nums;
}

.ml-item.is-active .ml-item__count {
  background: #dbe4ff;
  color: var(--tc-primary);
}

.ml-item__meta {
  font-size: 11.5px;
  color: var(--tc-faint);
}

.ml-item__bar {
  display: block;
  height: 4px;
  border-radius: 999px;
  background: #e9edf4;
  overflow: hidden;
  margin-top: 3px;
}

.ml-item__bar i {
  display: block;
  height: 100%;
  border-radius: 999px;
  transition: width 0.35s ease;
}

.ml-item__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 4px;
}

.chip {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 600;
  background: #f1f4fa;
  color: #64748b;
  white-space: nowrap;
}

.chip--started {
  background: #e8f0fe;
  color: #2563eb;
}
.chip--review {
  background: #fff4e5;
  color: #b45309;
}
.chip--blocked {
  background: #feeceb;
  color: #dc2626;
}
.chip--done {
  background: #e9f9ef;
  color: #15803d;
}

.risk-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 270px;
  overflow-y: auto;
}

/* 仅手机端显示：风险列表展开开关 */
.risk-more {
  display: none;
}

.risk-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  width: 100%;
  padding: 7px 8px;
  border: none;
  border-radius: 8px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font: inherit;
  color: inherit;
}

.risk-item:hover {
  background: #f6f8fc;
}

.risk-item__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-top: 5px;
  flex: none;
  background: #d97706;
}

.risk-item--danger .risk-item__dot {
  background: #dc2626;
}

.risk-item__body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.risk-item__title {
  font-size: 12px;
  color: var(--tc-text);
  line-height: 1.45;
}

.risk-item--danger .risk-item__title {
  color: #b91c1c;
}

.risk-item__meta {
  font-size: 11px;
  color: var(--tc-faint);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 220px;
}

.ml-item:focus-visible,
.risk-item:focus-visible {
  outline: 2px solid var(--tc-primary);
  outline-offset: 1px;
}

/* 平板：侧栏折到内容上方，两卡并排 */
@media (max-width: 1180px) {
  .sidebar {
    width: 100%;
    flex-direction: row;
    flex-wrap: wrap;
  }
  .side-card {
    flex: 1 1 320px;
  }
}

/* 手机：主线改为横向滑动卡片，风险卡片收紧 */
@media (max-width: 768px) {
  .sidebar {
    flex-direction: column;
    flex-wrap: nowrap;
    gap: 10px;
  }

  .side-card {
    flex: none;
    width: 100%;
    padding: 10px 10px 9px;
    border-radius: 13px;
  }

  .side-card__head {
    padding: 0 2px 7px;
  }

  .side-card .card-title {
    font-size: 13.5px;
  }

  .ml-list {
    flex-direction: row;
    gap: 8px;
    overflow-x: auto;
    margin: 0 -2px;
    padding: 0 2px 4px;
    scroll-snap-type: x proximity;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
  }

  .ml-list::-webkit-scrollbar {
    display: none;
  }

  .ml-item {
    flex: 0 0 auto;
    width: 154px;
    padding: 8px 9px;
    gap: 7px;
    border: 1px solid var(--tc-line-soft);
    border-radius: 10px;
    background: #fff;
    scroll-snap-align: start;
  }

  .ml-item.is-active {
    background: var(--tc-primary-soft);
    border-color: #cfd9ff;
  }

  .ml-item__dot {
    margin-top: 4px;
  }

  .ml-item__name {
    font-size: 12.5px;
  }

  .ml-item__chips {
    display: none;
  }

  .ml-item__meta {
    font-size: 11px;
  }

  .risk-list {
    max-height: 128px;
  }

  .risk-list.is-expanded {
    max-height: 260px;
  }

  .risk-list:not(.is-expanded) .risk-item:nth-child(n + 3) {
    display: none;
  }

  .risk-more {
    display: inline-flex;
    align-items: center;
    height: 30px;
    margin: 4px 2px 0;
    padding: 0 8px;
    border: none;
    border-radius: 7px;
    background: transparent;
    color: var(--tc-primary);
    font: inherit;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
  }

  .side-card .empty-hint {
    padding: 5px 4px 4px;
    text-align: left;
    font-size: 12px;
  }

  .risk-item {
    padding: 6px 6px;
  }

  .risk-item__meta {
    max-width: none;
  }
}
</style>
