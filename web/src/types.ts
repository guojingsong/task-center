export type Status =
  | "todo"
  | "started"
  | "blocked"
  | "review"
  | "accepted"
  | "rejected"
  | "done"
  | "cancelled";

export interface StatusMeta {
  value: Status;
  label: string;
  color: string;
  desc: string;
}

export type Category = "meta" | "project" | "tool";

export interface CategoryMeta {
  value: Category;
  label: string;
  color: string;
  desc: string;
}

export interface PriorityMeta {
  value: string;
  label: string;
  color: string;
}

export interface TransitionDef {
  to: Status;
  verb: string;
  label: string;
  from: Status[];
  roles: string[];
  require_reason?: boolean;
  require_subtasks_all_done?: boolean;
}

export interface Meta {
  version: string;
  node_types: { value: string; label: string }[];
  statuses: StatusMeta[];
  categories: CategoryMeta[];
  priorities: PriorityMeta[];
  transitions: TransitionDef[];
  agent_roles: { value: string; label: string }[];
  event_labels: Record<string, string>;
  heartbeat_ttl_s: number;
  auth_required: boolean;
}

export interface ContainerStats {
  total: number;
  counts: Record<Status, number>;
  progress: number;
  health: string;
}

export interface TestInfo {
  cmd?: string;
  exit_code?: number;
}

/** 任务用量（P-54 / B3）：只含已上报字段，缺失字段视为未知（不补 0）。 */
export type UsageMap = Record<string, number>;

export interface UsageFieldStat {
  sum: number;
  reported: number;
  unknown: number;
  derived?: number;
}

export interface UsageSummary {
  tasks_total: number;
  tasks_reported: number;
  tasks_unknown: number;
  fields: Record<string, UsageFieldStat>;
}

export interface SubtaskNode {
  uid: string;
  type: "subtask";
  id: string;
  task_id: string;
  title: string;
  description: string;
  status: "todo" | "done";
  done: boolean;
  evidence: string;
  tests: TestInfo | null;
  done_at: string | null;
  done_by: string | null;
  sort_order: number;
}

export interface TaskNode {
  uid: string;
  type: "task";
  id: string;
  milestone_id: string;
  title: string;
  description: string;
  status: Status;
  status_label: string;
  status_color: string;
  category: Category;
  category_label: string;
  category_color: string;
  category_desc: string;
  priority: string;
  priority_label: string;
  priority_color: string;
  assignee: string | null;
  assignee_name: string;
  reviewer: string | null;
  reviewer_name: string;
  depends_on: string[];
  write_scope: string[];
  refs: string[];
  tags: string[];
  base_commit: string;
  sla_hours: number | null;
  due_at: string | null;
  usage: UsageMap | null;
  reap_count: number;
  progress: number;
  subtask_total: number;
  subtask_done: number;
  started_at: string | null;
  submitted_at: string | null;
  accepted_at: string | null;
  done_at: string | null;
  last_progress_at: string | null;
  blocked_reason: string;
  reject_reason: string;
  version: number;
  source: string;
  created_at: string;
  created_by: string;
  updated_at: string;
  children: SubtaskNode[];
}

export interface MilestoneNode {
  uid: string;
  type: "milestone";
  id: string;
  mainline_id: string;
  name: string;
  description: string;
  sort_order: number;
  created_at: string;
  updated_at: string;
  stats: ContainerStats;
  progress: number;
  health: string;
  children: TaskNode[];
}

export interface MainlineNode {
  uid: string;
  type: "mainline";
  id: string;
  name: string;
  description: string;
  color: string;
  owner: string;
  sort_order: number;
  created_at: string;
  updated_at: string;
  stats: ContainerStats;
  progress: number;
  health: string;
  children: MilestoneNode[];
}

export interface TreeResponse {
  generated_at: string;
  seq: number;
  mainlines: MainlineNode[];
  stats: ContainerStats;
}

export type AgentRole = "owner" | "reviewer" | "executor";

export interface Agent {
  id: string;
  name: string;
  role: AgentRole;
  role_label: string;
  kind: string;
  machine: string;
  scheduler: string;
  title: string;
  note: string;
  status: string;
  current_task_id: string | null;
  last_heartbeat_at: string | null;
  online: boolean;
  last_heartbeat_age_s: number | null;
}

export interface AgentsResponse {
  generated_at: string;
  heartbeat_ttl_s: number;
  online: number;
  total: number;
  items: Agent[];
}

export interface TaskEvent {
  seq: number;
  ts: string;
  type: string;
  entity_type: string;
  entity_id: string;
  task_id: string | null;
  actor: string;
  from_status: Status | null;
  to_status: Status | null;
  message: string;
  data: Record<string, any>;
}

export interface TaskBrief {
  id: string;
  title: string;
  status: Status;
  status_label: string;
  assignee: string | null;
}

export interface TaskDetail {
  task: TaskNode;
  mainline: { id: string; name: string; color: string } | null;
  milestone: { id: string; name: string } | null;
  subtasks: SubtaskNode[];
  depends_on: TaskBrief[];
  dependents: TaskBrief[];
  events: TaskEvent[];
  generated_at: string;
  /** 仅转交 / 回收等动作的响应附带：告警（如 target_offline）、幂等回放标记 */
  warnings?: string[];
  handoff?: { from: string; to: string; reason: string; target_online: boolean };
  reaped?: boolean;
  already?: boolean;
  reap_count?: number;
  idempotent_replay?: boolean;
}

export interface Risk {
  code: string;
  level: "danger" | "warning" | string;
  task_id: string;
  title: string;
  assignee: string | null;
  status: Status;
  since: string | null;
  age_hours: number | null;
  message: string;
  /** 离线占卡风险可显式回收（Owner） */
  reapable?: boolean;
  last_heartbeat_at?: string | null;
  due_at?: string | null;
  due_source?: string;
}

export interface CategorySummary {
  category: Category;
  label: string;
  color: string;
  total: number;
  by_status: Record<Status, number>;
}

export interface Summary {
  generated_at: string;
  seq: number;
  totals: {
    mainlines: number;
    milestones: number;
    tasks: number;
    subtasks: number;
    subtasks_done: number;
  };
  by_status: Record<Status, number>;
  non_cancelled: number;
  done_rate: number;
  avg_progress: number;
  wip: number;
  agents: {
    total: number;
    online: number;
    items: { id: string; name: string; role: string; online: boolean; status: string; current_task_id: string | null; last_heartbeat_at: string | null }[];
  };
  by_assignee: { assignee: string; total: number; started: number; review: number; blocked: number; done: number; todo: number; other: number }[];
  by_category: CategorySummary[];
  usage: UsageSummary;
  risks: Risk[];
}

export interface Identity {
  id: string;
  name: string;
  role: AgentRole;
  role_label?: string;
}

export interface ActionDef {
  to: Status;
  verb: string;
  label: string;
  requireReason: boolean;
  requireSubtasks?: boolean;
}

export interface ApiErrorShape {
  error?: string;
  message?: string;
  detail?: unknown;
}

// ------------------------------ AI 知识改进点（/improvements） ------------------------------
export type ImprovementStatus = "open" | "adopted" | "implemented";

export interface ImprovementCardMeta {
  no: string;
  title: string;
  card_status: string;
  gap_note: string;
  theme: string;
  v2_landing: string;
  primary_refs: string;
  review_level: string;
  file: string;
}

export interface ImprovementLinkedTask {
  id: string;
  title: string;
  status: Status;
  status_label: string;
  status_color: string;
  priority: string;
  assignee: string | null;
  category: Category;
  category_label: string;
}

export interface ImprovementImplemented {
  at: string;
  summary: string;
  api: string[];
  tests: string;
}

export interface ImprovementItem {
  id: string;
  group: "high" | "low";
  group_label: string;
  priority: string;
  priority_label: string;
  priority_color: string;
  status: ImprovementStatus;
  status_label: string;
  status_color: string;
  category: Category;
  category_label: string;
  category_color: string;
  title: string;
  cards: string[];
  card_meta: ImprovementCardMeta[];
  approach: string;
  current: string;
  suggestion: string;
  decision?: string;
  implemented?: ImprovementImplemented;
  linked_tasks: ImprovementLinkedTask[];
}

export interface ImprovementAligned {
  key: string;
  title: string;
  detail: string;
}

export interface ImprovementSource {
  patterns_dir?: string;
  cards_total?: number;
  cards_adopted?: number;
  cards_verified?: number;
  cards_used?: number;
  cards_used_list?: string[];
  atlas?: string;
  generator?: string;
}

export interface ImprovementsResponse {
  generated_at: string | null;
  source: ImprovementSource;
  summary: {
    total: number;
    filtered: number;
    high: number;
    low: number;
    by_status: Record<ImprovementStatus, number>;
    implemented: number;
    adopted: number;
    open: number;
    linked: number;
    decision_required: number;
  };
  statuses: { value: ImprovementStatus; label: string; color: string; count: number }[];
  groups: { value: "high" | "low"; label: string; desc: string; count: number }[];
  items: ImprovementItem[];
  aligned: ImprovementAligned[];
  usage: string[];
  process: { formal_upgrade_pending?: boolean; note?: string };
}

export interface ImprovementTaskResult {
  created: boolean;
  task: TaskNode;
  improvement: ImprovementItem;
}


/* ---------------- 执行体规则管理 ---------------- */
export interface ExecutorMachine {
  id: string;
  code: string;
  name: string;
  role: string;
  os: string;
  python_path: string;
  repo_path: string;
  shared_dir: string;
  drive_map: string;
  ssh_access: string;
  public_net: string;
  github_use: string;
  scheduler_note: string;
  notes: string;
  sort_order: number;
  updated_at: string;
  updated_by: string;
}

export interface ExecutorSlot {
  id: string;
  agent_id: string;
  name: string;
  machine_id: string;
  machine_name: string;
  kind: string;
  kind_label: string;
  scheduler: string;
  trigger_text: string;
  title: string;
  duties: string;
  traits: string;
  prompt_source: string;
  prompt_file: string;
  managed_prompt: string;
  generated_prompt: string;
  prompt_dirty: boolean;
  trigger_minutes: string;
  rrule: string;
  task_count: number;
  schedule_state: string;
  managed_schedule_prompt: string;
  generated_schedule_prompt: string;
  schedule_prompt_dirty: boolean;
  schedule_file: string;
  sort_order: number;
  updated_at: string;
  updated_by: string;
}

export interface ExecutorGlobal {
  rules: string;
  updated_at: string;
  updated_by: string;
}

export interface ExecutorsResponse {
  generated_at: string;
  runtime: { dir: string; available: boolean; prompt_dir: string; snapshot: string };
  global: ExecutorGlobal;
  machines: ExecutorMachine[];
  slots: ExecutorSlot[];
  meta: { kinds: { value: string; label: string }[]; machine_ids: string[] };
}

export interface ExecutorPromptPreview {
  slot_id: string;
  text: string;
  managed_prompt: string;
  dirty: boolean;
  prompt_file: string;
  prompt_path: string;
  file_exists: boolean;
  schedule_text: string;
  managed_schedule_prompt: string;
  schedule_dirty: boolean;
  schedule_file: string;
  schedule_path: string;
  schedule_file_exists: boolean;
  updated_at: string;
  updated_by: string;
}

export interface ExecutorPromptWriteResult {
  slot_id: string;
  kind: string;
  text: string;
  prompt_file: string;
  file_written: boolean;
  warning: string;
  updated_at: string;
  updated_by: string;
}


/* ---------------- 触发调用（任务中心 → TTT 触发台） ---------------- */
export interface TriggerPreset {
  id: string;
  label: string;
  target: string;
  desc: string;
}

export interface TriggerPresetsResponse {
  presets: TriggerPreset[];
  targets: { value: string; label: string }[];
  upstream: string;
  available: boolean;
}

export interface TriggerResult {
  ok: boolean;
  rc?: number;
  detail?: string;
  event?: string;
  target?: string;
  requested_by?: string;
  preset?: string;
}

export interface TriggerRecentItem {
  ts: string;
  target: string;
  ok: boolean;
  head: string;
  info?: { method?: string; session_id?: string; model?: string; status?: string };
}

export interface TriggerRecentResponse {
  items: TriggerRecentItem[];
  warning?: string;
}


export interface TimerItem {
  id: string;
  name: string;
  status: string;
  active: boolean;
  rrule: string;
  next_run: string | null;
  owner: string;
  mine: boolean | null;
}

export interface TimersResponse {
  available: boolean;
  reason?: string;
  identity?: string;
  timers: TimerItem[];
}

export interface TimerActionResponse {
  ok: boolean;
  action?: string;
  detail?: string;
  n?: number;
  changed?: { id: string; name: string; to: string }[];
}


export interface MarvisTimerItem {
  id: string;
  name: string;
  status: number | string;
  active: boolean;
  time_value: string;
  type: string;
  n_exec: number;
  last_exec: string;
  file: string;
}

export interface MarvisTimersResponse {
  available: boolean;
  reason?: string;
  dir?: string;
  timers: MarvisTimerItem[];
}
