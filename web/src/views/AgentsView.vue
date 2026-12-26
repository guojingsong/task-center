<script setup lang="ts">
import { computed, onMounted } from "vue";
import { useRouter } from "vue-router";
import { Bell, Connection, Monitor, Refresh } from "@element-plus/icons-vue";
import { useTaskStore } from "../stores/task";
import { ageText, fmtShort, initialOf } from "../lib/format";
import type { Agent, TaskEvent } from "../types";

const store = useTaskStore();
const router = useRouter();

const agents = computed(() => store.agents);
const events = computed(() => store.recentEvents);
const onlineCount = computed(() => agents.value.filter((a) => a.online).length);

const STATUS_TEXT: Record<string, string> = { idle: "空闲", busy: "忙碌", blocked: "受阻", offline: "离线" };
const ROLE_CLASS: Record<string, string> = { owner: "owner", reviewer: "reviewer", executor: "executor" };
const AVATAR_COLORS = ["#3451b2", "#0f766e", "#b45309", "#7c3aed", "#be185d", "#0369a1", "#4d7c0f", "#b91c1c"];

function avatarColor(id: string): string {
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return AVATAR_COLORS[h % AVATAR_COLORS.length];
}

function taskLabel(id?: string | null): string {
  if (!id) return "";
  const t = store.taskIndex.get(id);
  return t ? `${t.id} · ${t.title}` : id;
}

function openTask(id?: string | null): void {
  if (!id) return;
  void router.push({ path: "/", query: { task: id } });
}

function eventLabel(type: string): string {
  return store.meta?.event_labels?.[type] || type;
}

function eventColor(ev: TaskEvent): string {
  if (ev.type === "task.transitioned") {
    return store.meta?.statuses.find((s) => s.value === ev.to_status)?.color || "#3451b2";
  }
  if (ev.type === "subtask.completed") return "#16a34a";
  if (ev.type === "subtask.reopened") return "#d97706";
  if (ev.type === "task.created") return "#3451b2";
  if (ev.type === "task.progress") return "#2563eb";
  if (ev.type === "agent.heartbeat") return "#0f766e";
  return "#94a3b8";
}

function statusClass(agent: Agent): string {
  if (!agent.online) return "offline";
  return agent.status || "idle";
}

onMounted(() => {
  void store.refreshAll();
});
</script>

<template>
  <div class="agents-view">
    <div class="page-head">
      <div>
        <h1 class="page-head__title">执行体与实时事件</h1>
        <p class="page-head__desc">每个执行 AI 通过心跳与状态接口实时上报；下面看到的是最近一次心跳与全局事件流（SSE 推送，断线自动切换轮询兜底）。</p>
      </div>
      <div class="head-stats">
        <span class="head-pill head-pill--online"><i /> 在线 {{ onlineCount }}</span>
        <span class="head-pill">执行体 {{ agents.length }} 个</span>
        <span class="head-pill">心跳 TTL {{ store.meta?.heartbeat_ttl_s ?? 180 }}s</span>
        <el-button size="small" :loading="store.refreshing" @click="store.refreshAll()">
          <el-icon style="margin-right: 4px"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <div class="agents-grid">
      <section class="agents-col">
        <div class="tc-card panel">
          <div class="panel__head card-head">
            <h3 class="card-title"><el-icon><Monitor /></el-icon>执行体清单</h3>
            <span class="card-sub">在线判定：最近心跳在 TTL 内</span>
          </div>
          <div class="agent-list">
            <article v-for="a in agents" :key="a.id" class="agent" :class="{ 'is-offline': !a.online }">
              <span class="agent__avatar" :style="{ background: avatarColor(a.id) }">{{ initialOf(a.name) }}</span>
              <div class="agent__main">
                <div class="agent__line">
                  <span class="agent__name">{{ a.name }}</span>
                  <span class="agent__id mono">{{ a.id }}</span>
                  <span class="role-tag" :class="`role-tag--${ROLE_CLASS[a.role] || 'executor'}`">{{ a.role_label }}</span>
                </div>
                <div class="agent__meta">
                  <span>{{ a.title || a.kind }}</span>
                  <span class="dot-sep">·</span>
                  <span>{{ a.machine || "—" }}</span>
                  <span class="dot-sep">·</span>
                  <span>调度：{{ a.scheduler || "—" }}</span>
                </div>
                <div v-if="a.note" class="agent__note">{{ a.note }}</div>
              </div>
              <div class="agent__side">
                <div class="beat" :class="`beat--${statusClass(a)}`">
                  <i class="beat__dot" />
                  <span>{{ a.online ? "在线" : "离线" }} · {{ ageText(a.last_heartbeat_age_s) }}</span>
                </div>
                <div class="agent__state">
                  <span class="state-mini">{{ STATUS_TEXT[a.status] || a.status }}</span>
                  <button v-if="a.current_task_id" class="task-link" @click="openTask(a.current_task_id)">{{ taskLabel(a.current_task_id) }}</button>
                  <span v-else class="no-task">当前无任务</span>
                </div>
              </div>
            </article>
          </div>
        </div>

        <div class="tc-card panel connect-card">
          <div class="panel__head card-head">
            <h3 class="card-title"><el-icon><Connection /></el-icon>执行体如何实时上报</h3>
            <router-link to="/api-guide" class="link-more">完整接口指南 →</router-link>
          </div>
          <div class="connect-grid">
            <div class="connect-step">
              <span class="step-no">1</span>
              <div><b>心跳</b><p>定时上报在线状态与当前任务；任何写操作也会自动刷新心跳。</p><code>POST /api/v1/agents/{id}/heartbeat</code></div>
            </div>
            <div class="connect-step">
              <span class="step-no">2</span>
              <div><b>取活与开工</b><p>查询分配给自己的任务，开始 / 上报进度 / 勾选验收项。</p><code>GET /api/v1/agents/{id}/work</code></div>
            </div>
            <div class="connect-step">
              <span class="step-no">3</span>
              <div><b>提交验收</b><p>全部验收项完成后提交验收；验收人通过后由主控合入关闭。</p><code>POST /api/v1/tasks/{id}/transition</code></div>
            </div>
          </div>
        </div>
      </section>

      <section class="events-col">
        <div class="tc-card panel events-panel">
          <div class="panel__head card-head">
            <h3 class="card-title"><el-icon><Bell /></el-icon>实时事件流</h3>
            <span class="live-flag" :class="`live-flag--${store.realtime}`"><i />{{ store.realtime === "sse" ? "SSE 实时" : store.realtime === "polling" ? "轮询兜底" : store.realtime }}</span>
          </div>
          <div v-if="!events.length" class="empty-hint">暂无事件</div>
          <div v-else class="feed">
            <button v-for="ev in events" :key="ev.seq" class="feed-item" :class="{ 'is-clickable': !!ev.task_id }" @click="openTask(ev.task_id)">
              <span class="feed-item__dot" :style="{ background: eventColor(ev) }" />
              <span class="feed-item__body">
                <span class="feed-item__head">
                  <span class="feed-item__type">{{ eventLabel(ev.type) }}</span>
                  <span class="feed-item__actor mono">{{ ev.actor }}</span>
                  <span class="feed-item__time">{{ fmtShort(ev.ts) }}</span>
                  <span class="feed-item__seq">#{{ ev.seq }}</span>
                </span>
                <span class="feed-item__msg">
                  <span v-if="ev.task_id" class="feed-item__task mono">{{ ev.task_id }}</span>
                  {{ ev.message }}
                </span>
              </span>
            </button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.head-stats {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.head-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border-radius: 999px;
  background: #fff;
  border: 1px solid var(--tc-line);
  font-size: 12px;
  color: var(--tc-muted);
  white-space: nowrap;
}

.head-pill--online {
  color: #15803d;
  background: #ecfdf3;
  border-color: #bbf7d0;
}

.head-pill--online i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #16a34a;
}

.agents-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.agents-col {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.panel {
  padding: 16px;
}

.panel__head {
  margin-bottom: 10px;
}

.panel__head .card-title .el-icon {
  color: var(--tc-muted);
  font-size: 15px;
}

.agent-list {
  display: flex;
  flex-direction: column;
}

.agent {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  padding: 11px 4px;
  border-bottom: 1px solid var(--tc-line-soft);
}

.agent:last-child {
  border-bottom: none;
}

.agent.is-offline {
  opacity: 0.82;
}

.agent__avatar {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  color: #fff;
  font-weight: 700;
  font-size: 14px;
  display: grid;
  place-items: center;
  flex: none;
  margin-top: 1px;
}

.agent__main {
  flex: 1;
  min-width: 0;
}

.agent__line {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.agent__name {
  font-size: 13.5px;
  font-weight: 650;
  color: var(--tc-ink);
}

.agent__id {
  font-size: 11px;
  color: var(--tc-muted);
  background: #f1f4fa;
  border-radius: 4px;
  padding: 1px 5px;
}

.role-tag {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6px;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 600;
  white-space: nowrap;
}

.role-tag--owner {
  background: #eef2ff;
  color: #3451b2;
}
.role-tag--reviewer {
  background: #e6f7f5;
  color: #0f766e;
}
.role-tag--executor {
  background: #fff4e5;
  color: #b45309;
}

.agent__meta {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--tc-muted);
}

.dot-sep {
  color: #cbd5e1;
}

.agent__note {
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--tc-faint);
}

.agent__side {
  flex: none;
  width: 176px;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}

.beat {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--tc-muted);
  white-space: nowrap;
}

.beat__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #cbd5e1;
}

.beat--idle .beat__dot {
  background: #16a34a;
}
.beat--idle {
  color: #15803d;
}
.beat--busy .beat__dot {
  background: #2563eb;
}
.beat--busy {
  color: #1d4ed8;
}
.beat--blocked .beat__dot {
  background: #dc2626;
}
.beat--blocked {
  color: #b91c1c;
}
.beat--offline {
  color: var(--tc-faint);
  font-weight: 500;
}

.agent__state {
  display: flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  font-size: 11.5px;
}

.state-mini {
  flex: none;
  font-size: 10.5px;
  color: var(--tc-muted);
  background: #f1f4fa;
  border-radius: 4px;
  padding: 0 5px;
  height: 18px;
  display: inline-flex;
  align-items: center;
}

.task-link {
  border: none;
  background: transparent;
  padding: 0;
  color: var(--tc-primary);
  font-size: 11.5px;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 130px;
  text-align: right;
}

.task-link:hover {
  text-decoration: underline;
}

.no-task {
  color: var(--tc-faint);
}

.connect-card .link-more {
  font-size: 12px;
  color: var(--tc-primary);
  font-weight: 500;
}

.connect-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.connect-step {
  display: flex;
  gap: 8px;
  padding: 10px 11px;
  border: 1px solid var(--tc-line-soft);
  border-radius: 9px;
  background: #fafbfd;
}

.step-no {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--tc-primary);
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  display: grid;
  place-items: center;
  flex: none;
}

.connect-step b {
  font-size: 12.5px;
  color: var(--tc-ink);
}

.connect-step p {
  margin: 2px 0 5px;
  font-size: 11.5px;
  color: var(--tc-muted);
  line-height: 1.55;
}

.connect-step code {
  display: block;
  font-family: var(--tc-mono);
  font-size: 10.5px;
  color: #475569;
  background: #eef2f8;
  border-radius: 4px;
  padding: 2px 5px;
  word-break: break-all;
}

.events-col {
  min-width: 0;
}

.events-panel {
  position: sticky;
  top: 72px;
}

.live-flag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--tc-muted);
  background: #f1f4fa;
}

.live-flag i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.live-flag--sse {
  color: #15803d;
  background: #ecfdf3;
}
.live-flag--polling {
  color: #b45309;
  background: #fffbeb;
}

.feed {
  display: flex;
  flex-direction: column;
  max-height: calc(100vh - 200px);
  overflow-y: auto;
  margin: 0 -4px;
  padding: 0 4px;
}

.feed-item {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 9px 4px;
  border: none;
  border-bottom: 1px solid var(--tc-line-soft);
  background: transparent;
  text-align: left;
  font: inherit;
  color: inherit;
  cursor: default;
}

.feed-item.is-clickable {
  cursor: pointer;
}

.feed-item.is-clickable:hover {
  background: #f8fafc;
}

.feed-item__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-top: 6px;
  flex: none;
}

.feed-item__body {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.feed-item__head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.feed-item__type {
  font-size: 12px;
  font-weight: 650;
  color: var(--tc-ink);
}

.feed-item__actor {
  font-size: 10.5px;
  color: var(--tc-primary);
  background: var(--tc-primary-soft);
  border-radius: 4px;
  padding: 0 5px;
}

.feed-item__time,
.feed-item__seq {
  font-size: 10.5px;
  color: var(--tc-faint);
}

.feed-item__msg {
  font-size: 12px;
  color: #475569;
  line-height: 1.55;
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.feed-item__task {
  display: inline-block;
  font-size: 11px;
  font-weight: 600;
  color: var(--tc-primary);
  background: var(--tc-primary-soft);
  border-radius: 4px;
  padding: 0 5px;
  margin-right: 3px;
}

@media (max-width: 1180px) {
  .agents-grid {
    grid-template-columns: 1fr;
  }
  .events-panel {
    position: static;
  }
  .connect-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 768px) {
  .head-stats {
    gap: 6px;
  }

  .panel {
    padding: 13px 12px;
  }

  .panel__head {
    flex-wrap: wrap;
    gap: 6px 10px;
  }

  .agent {
    flex-wrap: wrap;
    gap: 8px 10px;
    padding: 12px 2px;
  }

  .agent__main {
    flex: 1 1 calc(100% - 46px);
  }

  .agent__side {
    width: 100%;
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 6px 8px;
    padding-left: 44px;
  }

  .task-link {
    max-width: 180px;
    text-align: left;
  }

  .agent__note {
    font-size: 12px;
  }

  .connect-step {
    padding: 10px;
  }

  .feed {
    max-height: none;
    overflow: visible;
  }
}
</style>
