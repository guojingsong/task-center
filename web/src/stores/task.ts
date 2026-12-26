import { computed, reactive, ref } from "vue";
import { defineStore } from "pinia";

import { api, ApiError, getToken, setToken as persistToken, streamUrl } from "../api";
import type {
  ActionDef,
  Agent,
  ContainerStats,
  Identity,
  MainlineNode,
  Meta,
  MilestoneNode,
  Status,
  Summary,
  TaskDetail,
  TaskEvent,
  TaskNode,
  TreeResponse,
} from "../types";

const IDENTITY_KEY = "tc_identity";

function loadSavedIdentity(): string {
  try {
    return localStorage.getItem(IDENTITY_KEY) || "W1";
  } catch {
    return "W1";
  }
}

function toIdentity(agent: Agent): Identity {
  return { id: agent.id, name: agent.name, role: agent.role, role_label: agent.role_label };
}

function computeStats(tasks: TaskNode[]): ContainerStats {
  const counts = { todo: 0, started: 0, blocked: 0, review: 0, accepted: 0, rejected: 0, done: 0, cancelled: 0 } as Record<Status, number>;
  let progressSum = 0;
  let n = 0;
  for (const t of tasks) {
    counts[t.status] = (counts[t.status] || 0) + 1;
    if (t.status !== "cancelled") {
      n += 1;
      progressSum += t.progress;
    }
  }
  return {
    total: tasks.length,
    counts,
    progress: n ? Math.round(progressSum / n) : 0,
    health: "planned",
  };
}

export const useTaskStore = defineStore("task", () => {
  const meta = ref<Meta | null>(null);
  const tree = ref<TreeResponse | null>(null);
  const summary = ref<Summary | null>(null);
  const agents = ref<Agent[]>([]);
  const recentEvents = ref<TaskEvent[]>([]);
  const selected = ref<TaskDetail | null>(null);
  const selectedId = ref<string | null>(null);
  const loading = ref(false);
  const refreshing = ref(false);
  const lastError = ref<string | null>(null);

  const identity = ref<Identity>({ id: loadSavedIdentity(), name: loadSavedIdentity(), role: "owner" });
  const token = ref<string>(getToken());
  const realtime = ref<"connecting" | "sse" | "polling" | "offline">("connecting");
  const lastEventAt = ref<string | null>(null);
  const lastSeq = ref(0);

  const filters = reactive({
    keyword: "",
    status: "all" as string,
    assignee: "all" as string,
    category: "all" as string,
    mainline: "all" as string,
    hideDone: false,
  });

  const identityCatalog = computed<Identity[]>(() =>
    agents.value.map((a) => ({ id: a.id, name: a.name, role: a.role, role_label: a.role_label })),
  );

  const filterActive = computed(
    () =>
      filters.status !== "all" ||
      filters.assignee !== "all" ||
      filters.category !== "all" ||
      filters.keyword.trim() !== "" ||
      filters.hideDone,
  );

  const displayTree = computed<MainlineNode[]>(() => {
    const src = tree.value?.mainlines ?? [];
    const kw = filters.keyword.trim().toLowerCase();
    const active = filterActive.value;
    const out: MainlineNode[] = [];
    for (const ml of src) {
      if (filters.mainline !== "all" && ml.id !== filters.mainline) continue;
      const milestones: MilestoneNode[] = [];
      for (const ms of ml.children) {
        let tasks = ms.children;
        if (active) {
          tasks = tasks.filter((t) => {
            if (filters.status !== "all" && t.status !== filters.status) return false;
            if (filters.assignee !== "all" && t.assignee !== filters.assignee) return false;
            if (filters.category !== "all" && t.category !== filters.category) return false;
            if (filters.hideDone && (t.status === "done" || t.status === "cancelled")) return false;
            if (kw) {
              const hay = [t.id, t.title, t.description, t.assignee_name, t.category_label || "", ...(t.tags || [])].join(" ").toLowerCase();
              if (!hay.includes(kw)) return false;
            }
            return true;
          });
          if (!tasks.length) continue;
        }
        const stats = active ? computeStats(tasks) : ms.stats;
        milestones.push({ ...ms, children: tasks, stats, progress: stats.progress });
      }
      if (active && !milestones.length) continue;
      const allTasks = milestones.flatMap((m) => m.children);
      const stats = active ? computeStats(allTasks) : ml.stats;
      out.push({ ...ml, children: milestones, stats, progress: stats.progress });
    }
    return out;
  });

  const taskIndex = computed<Map<string, TaskNode>>(() => {
    const map = new Map<string, TaskNode>();
    for (const ml of tree.value?.mainlines ?? []) {
      for (const ms of ml.children) {
        for (const t of ms.children) map.set(t.id, t);
      }
    }
    return map;
  });

  /** 全量任务（不受筛选影响），附带所属主线/里程碑信息，供概览页图表使用。 */
  const allTasks = computed<Array<TaskNode & { mainline_id: string; milestone_name: string }>>(() => {
    const out: Array<TaskNode & { mainline_id: string; milestone_name: string }> = [];
    for (const ml of tree.value?.mainlines ?? []) {
      for (const ms of ml.children) {
        for (const t of ms.children) out.push({ ...t, mainline_id: ml.id, milestone_name: ms.name });
      }
    }
    return out;
  });

  const allExpandableUids = computed<string[]>(() => {
    const uids: string[] = [];
    for (const ml of displayTree.value) {
      uids.push(ml.uid);
      for (const ms of ml.children) {
        uids.push(ms.uid);
        for (const t of ms.children) {
          if (t.children.length) uids.push(t.uid);
        }
      }
    }
    return uids;
  });

  const taskContainerUids = computed<string[]>(() => {
    const uids: string[] = [];
    for (const ml of displayTree.value) {
      uids.push(ml.uid);
      for (const ms of ml.children) uids.push(ms.uid);
    }
    return uids;
  });

  // ------------------------------ 数据拉取 ------------------------------
  let refreshSeq = 0;

  async function refresh(): Promise<void> {
    const mySeq = ++refreshSeq;
    refreshing.value = true;
    try {
      const [t, s, a] = await Promise.all([api.fetchTree(), api.fetchSummary(), api.fetchAgents()]);
      if (mySeq !== refreshSeq) return;
      tree.value = t;
      summary.value = s;
      agents.value = a.items;
      if (t.seq > lastSeq.value) lastSeq.value = t.seq;
      validateIdentity();
      if (selectedId.value) {
        try {
          const d = await api.fetchTask(selectedId.value);
          if (mySeq === refreshSeq) selected.value = d;
        } catch (e) {
          if (e instanceof ApiError && e.status === 404) {
            selectedId.value = null;
            selected.value = null;
          }
        }
      }
      lastError.value = null;
    } catch (e) {
      if (mySeq === refreshSeq) lastError.value = e instanceof Error ? e.message : String(e);
    } finally {
      if (mySeq === refreshSeq) refreshing.value = false;
    }
  }

  async function loadRecentEvents(): Promise<void> {
    try {
      const seq = summary.value?.seq ?? lastSeq.value ?? 0;
      const res = await api.fetchEvents(Math.max(0, seq - 100), 120);
      recentEvents.value = res.events.slice().reverse();
      if (res.seq > lastSeq.value) lastSeq.value = res.seq;
    } catch {
      /* 最近事件属于辅助信息，静默失败 */
    }
  }

  async function refreshAll(): Promise<void> {
    await refresh();
    await loadRecentEvents();
  }

  async function bootstrap(): Promise<void> {
    loading.value = true;
    try {
      if (!meta.value) meta.value = await api.fetchMeta();
      await refresh();
      await loadRecentEvents();
    } catch (e) {
      lastError.value = e instanceof Error ? e.message : String(e);
    } finally {
      loading.value = false;
    }
    connectStream();
  }

  // ------------------------------ 实时通道 ------------------------------
  let es: EventSource | null = null;
  let pollTimer: number | null = null;
  let refreshTimer: number | null = null;

  function scheduleRefresh(): void {
    if (refreshTimer !== null) return;
    refreshTimer = window.setTimeout(() => {
      refreshTimer = null;
      void refresh();
    }, 120);
  }

  function handleEvent(ev: TaskEvent): void {
    lastEventAt.value = ev.ts;
    if (typeof ev.seq === "number" && ev.seq > lastSeq.value) lastSeq.value = ev.seq;
    if (!recentEvents.value.some((e) => e.seq === ev.seq)) {
      recentEvents.value.unshift(ev);
      if (recentEvents.value.length > 100) recentEvents.value.length = 100;
    }
    scheduleRefresh();
  }

  function startPolling(): void {
    if (pollTimer !== null) return;
    pollTimer = window.setInterval(async () => {
      await refresh();
      try {
        const res = await api.fetchEvents(lastSeq.value, 100);
        if (res.events.length) {
          for (const ev of res.events) handleEvent(ev);
        } else if (res.seq > lastSeq.value) {
          lastSeq.value = res.seq;
        }
      } catch {
        /* 轮询失败静默，下一轮重试 */
      }
    }, 6000);
  }

  function stopPolling(): void {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function closeStream(): void {
    if (es) {
      es.close();
      es = null;
    }
    stopPolling();
  }

  function connectStream(): void {
    closeStream();
    if (typeof EventSource === "undefined") {
      realtime.value = "polling";
      startPolling();
      return;
    }
    realtime.value = "connecting";
    // 令牌变化后重新建立连接：EventSource 不能自定义请求头，令牌走查询参数
    const source = new EventSource(streamUrl());
    es = source;
    source.addEventListener("hello", () => {
      if (es !== source) return;
      realtime.value = "sse";
      stopPolling();
      scheduleRefresh();
      void loadRecentEvents();
    });
    source.addEventListener("task_event", (e: MessageEvent) => {
      if (es !== source) return;
      try {
        handleEvent(JSON.parse(e.data) as TaskEvent);
      } catch {
        /* 忽略无法解析的事件 */
      }
    });
    source.addEventListener("overflow", (e: MessageEvent) => {
      if (es !== source) return;
      // 服务端有界队列溢出 / 回放积压超限会下发 overflow 并主动断开本流：
      // 立即按全量刷新恢复，同时用轮询兜底；EventSource 自动重连时浏览器会带上 Last-Event-ID 续传
      realtime.value = "polling";
      startPolling();
      try {
        const payload = JSON.parse(e.data) as { seq?: number };
        if (typeof payload.seq === "number" && payload.seq > lastSeq.value) lastSeq.value = payload.seq;
      } catch {
        /* 忽略无法解析的溢出负载 */
      }
      void refresh();
      void loadRecentEvents();
    });
    source.onopen = () => {
      if (es !== source) return;
      realtime.value = "sse";
      stopPolling();
    };
    source.onerror = () => {
      if (es !== source) return;
      // EventSource 会自动重连；重连期间用轮询兜底保证界面不落后
      realtime.value = "polling";
      startPolling();
    };
  }

  // ------------------------------ 身份与令牌 ------------------------------
  function validateIdentity(): void {
    if (!agents.value.length) return;
    const cur = agents.value.find((a) => a.id === identity.value.id);
    if (cur) {
      identity.value = toIdentity(cur);
      return;
    }
    const fallback = agents.value.find((a) => a.id === "W1") || agents.value[0];
    identity.value = toIdentity(fallback);
    try {
      localStorage.setItem(IDENTITY_KEY, fallback.id);
    } catch {
      /* 忽略 */
    }
  }

  function setIdentity(id: string): void {
    const a = agents.value.find((x) => x.id === id);
    if (!a) return;
    identity.value = toIdentity(a);
    try {
      localStorage.setItem(IDENTITY_KEY, id);
    } catch {
      /* 忽略 */
    }
  }

  async function applyToken(value: string): Promise<void> {
    persistToken(value.trim());
    token.value = getToken();
    meta.value = null;
    lastError.value = null;
    await bootstrap();
  }

  // ------------------------------ 选择与操作 ------------------------------
  async function selectTask(id: string): Promise<void> {
    selectedId.value = id;
    try {
      selected.value = await api.fetchTask(id);
      lastError.value = null;
    } catch (e) {
      selected.value = null;
      selectedId.value = null;
      lastError.value = e instanceof Error ? e.message : String(e);
    }
  }

  function closeTask(): void {
    selectedId.value = null;
    selected.value = null;
  }

  function applyDetail(detail: TaskDetail): void {
    if (selectedId.value === detail.task.id) selected.value = detail;
  }

  async function transition(taskId: string, to: Status, payload: { note?: string; reason?: string; ref?: string } = {}): Promise<void> {
    const detail = await api.transitionTask(identity.value.id, taskId, { to, ...payload });
    applyDetail(detail);
    await refresh();
  }

  async function completeSubtask(subtaskId: string, evidence: string, note = "", tests?: { cmd?: string; exit_code?: number }): Promise<void> {
    const body: { evidence: string; note: string; tests?: { cmd?: string; exit_code?: number } } = { evidence, note };
    if (tests) body.tests = tests;
    const detail = await api.completeSubtask(identity.value.id, subtaskId, body);
    applyDetail(detail);
    await refresh();
  }

  async function reopenSubtask(subtaskId: string, note = ""): Promise<void> {
    const detail = await api.reopenSubtask(identity.value.id, subtaskId, { note });
    applyDetail(detail);
    await refresh();
  }

  async function addSubtask(taskId: string, title: string, description = ""): Promise<void> {
    const detail = await api.addSubtask(identity.value.id, taskId, { title, description });
    applyDetail(detail);
    await refresh();
  }

  async function deleteSubtask(subtaskId: string): Promise<void> {
    const detail = await api.deleteSubtask(identity.value.id, subtaskId);
    applyDetail(detail);
    await refresh();
  }

  async function comment(taskId: string, message: string, kind: "comment" | "ruling" = "comment"): Promise<void> {
    const detail = await api.commentTask(identity.value.id, taskId, message, kind);
    applyDetail(detail);
    await refresh();
  }

  async function reportProgress(taskId: string, percent: number | null, message: string, usage?: Record<string, number>): Promise<void> {
    const body: { percent?: number; message?: string; usage?: Record<string, number> } = { message };
    if (percent !== null) body.percent = percent;
    if (usage && Object.keys(usage).length) body.usage = usage;
    const detail = await api.reportProgress(identity.value.id, taskId, body);
    applyDetail(detail);
    await refresh();
  }

  async function handoff(taskId: string, to: string, reason: string, note = ""): Promise<TaskDetail> {
    const detail = await api.handoffTask(identity.value.id, taskId, { to, reason, note });
    applyDetail(detail);
    await refresh();
    return detail;
  }

  async function reap(taskId: string, reason = "", force = false): Promise<TaskDetail> {
    const detail = await api.reapTask(identity.value.id, taskId, { reason, force });
    applyDetail(detail);
    await refresh();
    return detail;
  }

  function actionsFor(task: Pick<TaskNode, "status" | "assignee"> | null | undefined): ActionDef[] {
    if (!meta.value || !task) return [];
    const me = identity.value;
    return meta.value.transitions
      .filter((tr) => tr.from.includes(task.status as Status))
      .filter((tr) => {
        if (me.role === "owner") return true;
        if (me.role === "reviewer") return tr.roles.includes("reviewer");
        return tr.roles.includes("assignee") && task.assignee === me.id;
      })
      .map((tr) => ({
        to: tr.to,
        verb: tr.verb,
        label: tr.label,
        requireReason: Boolean(tr.require_reason),
        requireSubtasks: Boolean(tr.require_subtasks_all_done),
      }))
      .sort((a, b) => {
        const order: Record<string, number> = { submit: 1, accept: 2, merge: 3, start: 4, resume: 4, rework: 4, reopen: 4, reject: 6, block: 7, cancel: 8 };
        return (order[a.verb] ?? 99) - (order[b.verb] ?? 99);
      });
  }

  return {
    meta,
    tree,
    summary,
    agents,
    recentEvents,
    selected,
    selectedId,
    loading,
    refreshing,
    lastError,
    identity,
    token,
    realtime,
    lastEventAt,
    lastSeq,
    filters,
    identityCatalog,
    filterActive,
    displayTree,
    taskIndex,
    allTasks,
    allExpandableUids,
    taskContainerUids,
    bootstrap,
    refresh,
    refreshAll,
    loadRecentEvents,
    connectStream,
    selectTask,
    closeTask,
    setIdentity,
    applyToken,
    transition,
    completeSubtask,
    reopenSubtask,
    addSubtask,
    deleteSubtask,
    comment,
    reportProgress,
    handoff,
    reap,
    actionsFor,
  };
});
