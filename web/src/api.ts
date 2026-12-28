/** 任务中心 REST 客户端：统一附加令牌与操作者请求头，错误统一抛出 ApiError。 */
import type {
  Agent,
  AgentsResponse,
  ApiErrorShape,
  ExecutorPromptPreview,
  ExecutorPromptWriteResult,
  ExecutorsResponse,
  ImprovementTaskResult,
  ImprovementsResponse,
  Meta,
  Status,
  Summary,
  TaskDetail,
  TaskEvent,
  TaskNode,
  TreeResponse,
  TriggerPresetsResponse,
  TriggerRecentResponse,
  TriggerResult,
  TimersResponse,
  TimerActionResponse,
  MarvisTimersResponse,
} from "./types";

const TOKEN_KEY = "tc_api_token";
const EMPTY_DETAIL_MARK = Symbol("detail");

export class ApiError extends Error {
  status: number;
  code: string;
  detail: unknown;

  constructor(message: string, status: number, code = "http_error", detail: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setToken(value: string): void {
  try {
    if (value) localStorage.setItem(TOKEN_KEY, value);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* 忽略存储不可用 */
  }
}

/** 应用所在根地址（无尾斜杠）：根路径为 http://host:8900，网关子路径为 http://host/p/taskcenter。 */
export function appRoot(): string {
  try {
    return new URL("./", document.baseURI).toString().replace(/\/$/, "");
  } catch {
    return "http://127.0.0.1:8900";
  }
}

/** 接口根地址：随部署路径自动适配（根路径 /api/v1 或 /p/taskcenter/api/v1）。 */
export function apiRoot(): string {
  return `${appRoot()}/api/v1`;
}

export function streamUrl(): string {
  const token = getToken();
  return `${apiRoot()}/stream${token ? `?token=${encodeURIComponent(token)}` : ""}`;
}

async function request<T>(method: string, path: string, options: { body?: unknown; actor?: string; headers?: Record<string, string> } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...(options.headers || {}) };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (options.actor) headers["X-Actor"] = options.actor;
  const token = getToken();
  if (token) headers["X-TC-Token"] = token;

  let res: Response;
  try {
    res = await fetch(`${apiRoot()}${path}`, {
      method,
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError("无法连接任务中心服务，请确认后端已启动（默认 127.0.0.1:8900）", 0, "network_error");
  }

  const text = await res.text();
  let data: any = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    const shape = (data || {}) as ApiErrorShape;
    throw new ApiError(shape.message || `请求失败（HTTP ${res.status}）`, res.status, shape.error || "http_error", shape.detail ?? null);
  }
  return data as T;
}

function qs(params: Record<string, string | number | undefined | null>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  }
  return parts.length ? `?${parts.join("&")}` : "";
}

export const api = {
  fetchMeta: () => request<Meta>("GET", "/meta"),
  fetchHealth: () => request<Record<string, any>>("GET", "/health"),
  fetchTree: (params: { status?: string; assignee?: string; mainline?: string; category?: string; q?: string } = {}) =>
    request<TreeResponse>("GET", `/tree${qs(params)}`),
  fetchSummary: () => request<Summary>("GET", "/summary"),
  fetchAgents: () => request<AgentsResponse>("GET", "/agents"),
  fetchTask: (id: string) => request<TaskDetail>("GET", `/tasks/${encodeURIComponent(id)}`),
  fetchEvents: (afterSeq = 0, limit = 80, taskId?: string) =>
    request<{ seq: number; events: TaskEvent[]; count: number; has_more: boolean }>(
      "GET",
      `/events${qs({ after_seq: afterSeq, limit, task_id: taskId })}`,
    ),
  fetchAgentWork: (id: string) => request<Record<string, any>>("GET", `/agents/${encodeURIComponent(id)}/work`),

  fetchImprovements: (params: { status?: string; group?: string; q?: string } = {}) =>
    request<ImprovementsResponse>("GET", `/improvements${qs(params)}`),
  improvementToTask: (actor: string, id: string, body: Record<string, unknown> = {}) =>
    request<ImprovementTaskResult>("POST", `/improvements/${encodeURIComponent(id)}/task`, { actor, body }),

  createMainline: (actor: string, body: Record<string, unknown>) => request<any>("POST", "/mainlines", { actor, body }),
  updateMainline: (actor: string, id: string, body: Record<string, unknown>) =>
    request<any>("PATCH", `/mainlines/${encodeURIComponent(id)}`, { actor, body }),
  createMilestone: (actor: string, body: Record<string, unknown>) => request<any>("POST", "/milestones", { actor, body }),
  updateMilestone: (actor: string, id: string, body: Record<string, unknown>) =>
    request<any>("PATCH", `/milestones/${encodeURIComponent(id)}`, { actor, body }),

  createTask: (actor: string, body: Record<string, unknown>) => request<TaskDetail>("POST", "/tasks", { actor, body }),
  updateTask: (actor: string, id: string, body: Record<string, unknown>) =>
    request<TaskDetail>("PATCH", `/tasks/${encodeURIComponent(id)}`, { actor, body }),
  transitionTask: (
    actor: string,
    id: string,
    body: { to: Status; note?: string; reason?: string; ref?: string; expected_version?: number; idempotency_key?: string },
  ) => request<TaskDetail>("POST", `/tasks/${encodeURIComponent(id)}/transition`, { actor, body }),
  reportProgress: (actor: string, id: string, body: { percent?: number; message?: string; usage?: Record<string, number> }) =>
    request<TaskDetail>("POST", `/tasks/${encodeURIComponent(id)}/progress`, { actor, body }),
  commentTask: (actor: string, id: string, message: string, kind: "comment" | "ruling" = "comment") =>
    request<TaskDetail>("POST", `/tasks/${encodeURIComponent(id)}/comment`, { actor, body: { message, kind } }),
  /** 控制权转移（P-60 / A5）：响应可能带 warnings（target_offline） */
  handoffTask: (actor: string, id: string, body: { to: string; reason: string; note?: string }) =>
    request<TaskDetail>("POST", `/tasks/${encodeURIComponent(id)}/handoff`, { actor, body }),
  /** 显式回收（P-04 / A7）：Owner 释放离线负责人的占卡，幂等 */
  reapTask: (actor: string, id: string, body: { reason?: string; force?: boolean } = {}) =>
    request<TaskDetail>("POST", `/tasks/${encodeURIComponent(id)}/reap`, { actor, body }),

  addSubtask: (actor: string, taskId: string, body: { title: string; description?: string }) =>
    request<TaskDetail>("POST", `/tasks/${encodeURIComponent(taskId)}/subtasks`, { actor, body }),
  updateSubtask: (actor: string, subtaskId: string, body: { title?: string; description?: string }) =>
    request<TaskDetail>("PATCH", `/subtasks/${encodeURIComponent(subtaskId)}`, { actor, body }),
  deleteSubtask: (actor: string, subtaskId: string) =>
    request<TaskDetail>("DELETE", `/subtasks/${encodeURIComponent(subtaskId)}`, { actor }),
  completeSubtask: (actor: string, subtaskId: string, body: { evidence?: string; note?: string; tests?: { cmd?: string; exit_code?: number } }) =>
    request<TaskDetail>("POST", `/subtasks/${encodeURIComponent(subtaskId)}/complete`, { actor, body }),
  reopenSubtask: (actor: string, subtaskId: string, body: { note?: string } = {}) =>
    request<TaskDetail>("POST", `/subtasks/${encodeURIComponent(subtaskId)}/reopen`, { actor, body }),

  registerAgent: (actor: string, body: Record<string, unknown>) => request<Agent>("POST", "/agents", { actor, body }),

  /* ---- 执行体规则管理 ---- */
  fetchExecutors: () => request<ExecutorsResponse>("GET", "/executors"),
  updateExecutorMachine: (actor: string, id: string, body: Record<string, unknown>) =>
    request<any>("PATCH", `/executors/machines/${encodeURIComponent(id)}`, { actor, body }),
  updateExecutorSlot: (actor: string, id: string, body: Record<string, unknown>) =>
    request<any>("PATCH", `/executors/slots/${encodeURIComponent(id)}`, { actor, body }),
  updateExecutorGlobal: (actor: string, rules: string) =>
    request<{ rules: string; updated_at: string; updated_by: string }>("PUT", "/executors/global", { actor, body: { rules } }),
  fetchExecutorPrompt: (id: string) => request<ExecutorPromptPreview>("GET", `/executors/slots/${encodeURIComponent(id)}/prompt`),
  writeExecutorPrompt: (actor: string, id: string, text?: string, kind: "prompt" | "schedule" = "prompt") =>
    request<ExecutorPromptWriteResult>("POST", `/executors/slots/${encodeURIComponent(id)}/prompt/write`, {
      actor,
      body: { kind, ...(text === undefined ? {} : { text }) },
    }),
  heartbeat: (actor: string, agentId: string, body: Record<string, unknown>) =>
    request<Agent>("POST", `/agents/${encodeURIComponent(agentId)}/heartbeat`, { actor, body }),

  /* ---- 触发调用 ---- */
  fetchTriggerPresets: () => request<TriggerPresetsResponse>("GET", "/trigger/presets"),
  fetchTriggerRecent: () => request<TriggerRecentResponse>("GET", "/trigger/recent"),
  runTrigger: (actor: string, body: Record<string, unknown>) => request<TriggerResult>("POST", "/trigger", { actor, body }),
  fetchTimers: () => request<TimersResponse>("GET", "/trigger/timers"),
  setTimers: (actor: string, action: string, ids?: string[]) =>
    request<TimerActionResponse>("POST", "/trigger/timers", { actor, body: { action, ...(ids ? { ids } : {}) } }),
  fetchMarvisTimers: () => request<MarvisTimersResponse>("GET", "/trigger/marvis-timers"),
  setMarvisTimers: (actor: string, action: string, ids?: string[]) =>
    request<TimerActionResponse>("POST", "/trigger/marvis-timers", { actor, body: { action, ...(ids ? { ids } : {}) } }),
};

/** 从扁平任务列表构造 curl 示例（用于抽屉里的“复制接口调用”）。 */
export function curlForTransition(task: TaskNode, to: Status, actor: string, body: { note?: string; reason?: string } = {}): string {
  const token = getToken();
  const payload = JSON.stringify({ to, ...body }).replace(/"/g, '\\"');
  const auth = token ? `-H "X-TC-Token: ${token}" ` : "";
  return `curl -X POST "${apiRoot()}/tasks/${task.id}/transition" \\\n  -H "Content-Type: application/json" -H "X-Actor: ${actor}" ${auth}\\\n  -d "${payload}"`;
}

export { EMPTY_DETAIL_MARK };
