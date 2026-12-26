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
