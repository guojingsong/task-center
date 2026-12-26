<script setup lang="ts">
import { computed } from "vue";
import { Bell, CircleCheckFilled, Monitor, Tickets, VideoPlay, WarningFilled } from "@element-plus/icons-vue";
import { useTaskStore } from "../stores/task";

const store = useTaskStore();

interface Card {
  key: string;
  label: string;
  value: string | number;
  sub: string;
  tone: "indigo" | "blue" | "amber" | "red" | "green" | "violet";
  icon: unknown;
}

const cards = computed<Card[]>(() => {
  const s = store.summary;
  if (!s) {
    return [
      { key: "total", label: "任务总数", value: "—", sub: "加载中", tone: "indigo", icon: Tickets },
      { key: "started", label: "进行中", value: "—", sub: "WIP", tone: "blue", icon: VideoPlay },
      { key: "review", label: "待验收", value: "—", sub: "等待验收判定", tone: "amber", icon: Bell },
      { key: "blocked", label: "阻塞", value: "—", sub: "需要解除条件", tone: "red", icon: WarningFilled },
      { key: "done", label: "已完成", value: "—", sub: "完成率", tone: "green", icon: CircleCheckFilled },
      { key: "agents", label: "执行体在线", value: "—", sub: "心跳判定", tone: "violet", icon: Monitor },
    ];
  }
  return [
    {
      key: "total",
      label: "任务总数",
      value: s.totals.tasks,
      sub: `${s.totals.mainlines} 条主线 · ${s.totals.milestones} 个里程碑 · 验收项 ${s.totals.subtasks_done}/${s.totals.subtasks}`,
      tone: "indigo",
      icon: Tickets,
    },
    {
      key: "started",
      label: "进行中",
      value: s.by_status.started,
      sub: `在制 WIP ${s.wip}（含待验收、阻塞）`,
      tone: "blue",
      icon: VideoPlay,
    },
    {
      key: "review",
      label: "待验收",
      value: s.by_status.review,
      sub: s.by_status.review ? "等待验收人判定" : "当前没有待判定交付",
      tone: "amber",
      icon: Bell,
    },
    {
      key: "blocked",
      label: "阻塞",
      value: s.by_status.blocked,
      sub: s.risks.length ? `${s.risks.length} 条风险提示` : "暂无风险提示",
      tone: "red",
      icon: WarningFilled,
    },
    {
      key: "done",
      label: "已完成",
      value: s.by_status.done,
      sub: `完成率 ${s.done_rate}% · 平均进度 ${s.avg_progress}%`,
      tone: "green",
      icon: CircleCheckFilled,
    },
    {
      key: "agents",
      label: "执行体在线",
      value: `${s.agents.online}/${s.agents.total}`,
      sub: `在线判定：${store.meta?.heartbeat_ttl_s ?? 180} 秒内有心跳`,
      tone: "violet",
      icon: Monitor,
    },
  ];
});
</script>

<template>
  <section class="stats" aria-label="总览指标">
    <div v-for="c in cards" :key="c.key" class="stat tc-card" :class="`stat--${c.tone}`">
      <div class="stat__icon">
        <el-icon :size="18"><component :is="c.icon" /></el-icon>
      </div>
      <div class="stat__body">
        <div class="stat__label">{{ c.label }}</div>
        <div class="stat__value">{{ c.value }}</div>
        <div class="stat__sub" :title="c.sub">{{ c.sub }}</div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.stats {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.stat {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  padding: 13px 14px 12px;
  min-height: 86px;
}

.stat__icon {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  display: grid;
  place-items: center;
  flex: none;
  margin-top: 2px;
}

.stat--indigo .stat__icon {
  background: #eef2ff;
  color: #3451b2;
}
.stat--blue .stat__icon {
  background: #e8f0fe;
  color: #2563eb;
}
.stat--amber .stat__icon {
  background: #fff4e5;
  color: #d97706;
}
.stat--red .stat__icon {
  background: #feeceb;
  color: #dc2626;
}
.stat--green .stat__icon {
  background: #e9f9ef;
  color: #16a34a;
}
.stat--violet .stat__icon {
  background: #f1ebff;
  color: #7c3aed;
}

.stat__body {
  min-width: 0;
  flex: 1;
}

.stat__label {
  font-size: 12px;
  color: var(--tc-muted);
  font-weight: 500;
  line-height: 1.3;
}

.stat__value {
  font-size: 23px;
  font-weight: 700;
  color: var(--tc-ink);
  line-height: 1.25;
  letter-spacing: -0.01em;
  margin-top: 1px;
}

.stat__sub {
  font-size: 11.5px;
  color: var(--tc-faint);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  margin-top: 2px;
}

@media (max-width: 1400px) {
  .stats {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 760px) {
  .stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
