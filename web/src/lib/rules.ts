/** 前端侧权限与动作推导：与后端 domain.actor_can 保持同一口径（后端仍会二次校验）。 */
import type { ActionDef, Identity, Meta, Status, TaskNode } from "../types";

const VERB_ORDER: Record<string, number> = {
  submit: 1,
  accept: 2,
  merge: 3,
  start: 4,
  resume: 4,
  rework: 4,
  reopen: 4,
  reject: 6,
  block: 7,
  cancel: 8,
};

export function roleMatches(roles: string[], identity: Identity | null, assignee: string | null): boolean {
  if (!identity) return false;
  if (identity.role === "owner") return true;
  if (identity.role === "reviewer") return roles.includes("reviewer");
  if (identity.role === "executor") return roles.includes("assignee") && assignee === identity.id;
  return false;
}

export function availableActions(meta: Meta | null, task: Pick<TaskNode, "status" | "assignee"> | null | undefined, identity: Identity | null): ActionDef[] {
  if (!meta || !task || !identity) return [];
  return meta.transitions
    .filter((tr) => tr.from.includes(task.status as Status) && roleMatches(tr.roles, identity, task.assignee))
    .map((tr) => ({
      to: tr.to,
      verb: tr.verb,
      label: tr.label,
      requireReason: Boolean(tr.require_reason),
      requireSubtasks: Boolean(tr.require_subtasks_all_done),
    }))
    .sort((a, b) => (VERB_ORDER[a.verb] ?? 99) - (VERB_ORDER[b.verb] ?? 99));
}

export function isOwner(identity: Identity | null): boolean {
  return identity?.role === "owner";
}

export function canEditTask(identity: Identity | null, assignee: string | null): boolean {
  if (!identity) return false;
  return identity.role === "owner" || (identity.role === "executor" && assignee === identity.id);
}

/** 仅用于按钮视觉层级：主流程动作 primary，破坏性动作 danger，其余 default。 */
export function actionButtonType(action: ActionDef): "primary" | "danger" | "warning" | "default" {
  if (action.verb === "submit" || action.verb === "accept" || action.verb === "merge" || action.verb === "start" || action.verb === "resume" || action.verb === "rework") return "primary";
  if (action.verb === "reject" || action.verb === "cancel") return "danger";
  if (action.verb === "block") return "warning";
  return "default";
}
