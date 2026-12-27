"""领域模型常量：状态、优先级、状态机迁移表、角色权限与错误类型。

与 V2 任务中枢（hub_tasks）保持同一套 8 个状态值，便于验收后直接对接。
"""
from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------
TODO = "todo"
STARTED = "started"
BLOCKED = "blocked"
REVIEW = "review"
ACCEPTED = "accepted"
REJECTED = "rejected"
DONE = "done"
CANCELLED = "cancelled"

STATUS_ORDER = [TODO, STARTED, BLOCKED, REVIEW, ACCEPTED, REJECTED, DONE, CANCELLED]
TERMINAL_STATUSES = {DONE, CANCELLED}

STATUS_META: dict[str, dict[str, str]] = {
    TODO: {"label": "待开始", "color": "#64748b", "desc": "已分解排期，等待执行体开工"},
    STARTED: {"label": "进行中", "color": "#2563eb", "desc": "执行体已开工，正在推进"},
    BLOCKED: {"label": "阻塞", "color": "#dc2626", "desc": "遇到阻塞，需要外部条件解除"},
    REVIEW: {"label": "待验收", "color": "#d97706", "desc": "已提交交付，等待验收人判定"},
    ACCEPTED: {"label": "已验收", "color": "#0891b2", "desc": "验收通过，等待合入关闭"},
    REJECTED: {"label": "已退回", "color": "#e11d48", "desc": "验收未通过，退回执行体返工"},
    DONE: {"label": "已完成", "color": "#16a34a", "desc": "已合入并关闭"},
    CANCELLED: {"label": "已取消", "color": "#94a3b8", "desc": "不再执行"},
}

# ---------------------------------------------------------------------------
# 优先级（分级维度之一：P0 最高 ~ P3 最低）
# ---------------------------------------------------------------------------
PRIORITIES = ["P0", "P1", "P2", "P3"]
PRIORITY_META: dict[str, dict[str, str]] = {
    "P0": {"label": "P0 紧急", "color": "#dc2626"},
    "P1": {"label": "P1 高", "color": "#ea580c"},
    "P2": {"label": "P2 中", "color": "#2563eb"},
    "P3": {"label": "P3 低", "color": "#64748b"},
}

# ---------------------------------------------------------------------------
# 任务三类（业务归属，与优先级 / 状态正交）
#   meta    元工具：V2 本体（元项目、管理台、四域框架、模式库与治理）
#   project 作业项目：V2 管理/开发的 product 项目（rhgc-projects/<id>/）
#   tool    仓内工具：V2 自用、代码在 V2 仓里的工具（RS/CD/KB/任务中心/网关/看护…）
# ---------------------------------------------------------------------------
META_CATEGORY = "meta"
CATEGORY_ORDER = ["meta", "project", "tool"]
CATEGORY_META: dict[str, dict[str, str]] = {
    "meta": {"label": "元工具", "color": "#3451b2", "desc": "V2 本体：元项目、管理台、四域框架、模式库与治理"},
    "project": {"label": "作业项目", "color": "#0f766e", "desc": "V2 管理的作业项目（rhgc-projects 的产品/演示项目）"},
    "tool": {"label": "仓内工具", "color": "#b45309", "desc": "V2 使用、代码在 V2 仓内的工具（RS / CD / KB / 任务中心 / 网关…）"},
}


def normalize_category(value: Any) -> str:
    if value is None or value == "":
        return META_CATEGORY
    text = str(value).strip().lower()
    if text not in CATEGORY_META:
        raise AppError("invalid_category", f"未知任务类别：{value}（可选 meta / project / tool）")
    return text


def infer_category(task_id: str) -> str:
    """历史任务回填：M4~M6 模式卡核验与 W2/W3 复核归元工具；M1~M3 交付与任务中枢归仓内工具。"""
    tid = (task_id or "").upper()
    if tid.startswith(("M4-", "M5-", "M6-", "W2-", "W3-")):
        return "meta"
    if tid.startswith(("M1-", "M2-", "M3-", "V2-TASK-HUB")):
        return "tool"
    return META_CATEGORY


# ---------------------------------------------------------------------------
# 节点类型（树形结构 4 级）
# ---------------------------------------------------------------------------
NODE_TYPES = ["mainline", "milestone", "task", "subtask"]
NODE_TYPE_LABELS = {"mainline": "主线", "milestone": "里程碑", "task": "任务", "subtask": "验收项"}

# ---------------------------------------------------------------------------
# 状态机
#   每条迁移：
#     to      目标状态
#     verb    动作标识（用于事件与审计）
#     label   中文动作名
#     from    允许的起始状态
#     roles   允许操作的角色：owner / reviewer / assignee（任务的负责人）
#     require_reason  是否必须填写原因
#     require_subtasks_all_done  提交验收前全部验收项必须完成
# ---------------------------------------------------------------------------
TRANSITIONS: list[dict[str, Any]] = [
    {"to": STARTED, "verb": "start", "label": "开始", "from": [TODO], "roles": ["owner", "assignee"]},
    {"to": STARTED, "verb": "resume", "label": "恢复", "from": [BLOCKED], "roles": ["owner", "assignee"]},
    {"to": STARTED, "verb": "rework", "label": "返工", "from": [REJECTED], "roles": ["owner", "assignee"]},
    {"to": STARTED, "verb": "reopen", "label": "重新打开", "from": [ACCEPTED], "roles": ["owner"]},
    {"to": BLOCKED, "verb": "block", "label": "标记阻塞", "from": [STARTED], "roles": ["owner", "assignee"], "require_reason": True},
    {"to": REVIEW, "verb": "submit", "label": "提交验收", "from": [STARTED], "roles": ["owner", "assignee"], "require_subtasks_all_done": True},
    {"to": ACCEPTED, "verb": "accept", "label": "验收通过", "from": [REVIEW], "roles": ["owner", "reviewer"]},
    {"to": REJECTED, "verb": "reject", "label": "退回返工", "from": [REVIEW], "roles": ["owner", "reviewer"], "require_reason": True},
    {"to": DONE, "verb": "merge", "label": "合入完成", "from": [ACCEPTED], "roles": ["owner", "reviewer"]},
    {"to": CANCELLED, "verb": "cancel", "label": "取消", "from": [TODO, STARTED, BLOCKED, REVIEW, REJECTED], "roles": ["owner"], "require_reason": True},
]

AGENT_ROLES = ["owner", "reviewer", "executor"]
AGENT_ROLE_LABELS = {"owner": "主控 / Owner", "reviewer": "验收人", "executor": "执行体"}

# 事件类型 → 中文
EVENT_LABELS: dict[str, str] = {
    "mainline.created": "新建主线",
    "mainline.updated": "更新主线",
    "milestone.created": "新建里程碑",
    "milestone.updated": "更新里程碑",
    "task.created": "创建任务",
    "task.updated": "更新任务",
    "task.transitioned": "状态流转",
    "task.progress": "进度上报",
    "task.comment": "评论",
    "task.ruling": "裁定（Ruling）",
    "task.handed_off": "控制权转移",
    "task.reaped": "显式回收",
    "task.synced": "中枢同步",
    "task.acceptance": "验收记录（V2 中枢）",
    "task.priority": "优先级",
    "subtask.created": "新增验收项",
    "subtask.updated": "更新验收项",
    "subtask.completed": "验收项完成",
    "subtask.reopened": "验收项重开",
    "subtask.deleted": "删除验收项",
    "agent.registered": "登记执行体",
    "agent.heartbeat": "心跳",
}


class AppError(Exception):
    """业务错误，统一映射为 {"error": code, "message": ...}。"""

    def __init__(self, code: str, message: str, status: int = 400, detail: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.detail = detail


# ---------------------------------------------------------------------------
# 权限判定
# ---------------------------------------------------------------------------
def actor_can(actor: dict[str, Any] | None, transition: dict[str, Any], task: dict[str, Any]) -> bool:
    """role 为 owner 可执行全部迁移；reviewer 只能做验收类动作；executor 只能操作自己负责的任务。"""
    if not actor:
        return False
    role = actor.get("role")
    if role == "owner":
        return True
    roles = transition.get("roles", [])
    if role == "reviewer":
        return "reviewer" in roles
    if role == "executor":
        return "assignee" in roles and task.get("assignee") == actor.get("id")
    return False


def allowed_transitions(actor: dict[str, Any] | None, task: dict[str, Any]) -> list[dict[str, Any]]:
    status = task.get("status")
    out = []
    for tr in TRANSITIONS:
        if status in tr["from"] and actor_can(actor, tr, task):
            out.append({"to": tr["to"], "verb": tr["verb"], "label": tr["label"], "require_reason": bool(tr.get("require_reason"))})
    return out


def find_transition(from_status: str, to_status: str) -> dict[str, Any] | None:
    for tr in TRANSITIONS:
        if tr["to"] == to_status and from_status in tr["from"]:
            return tr
    return None


def normalize_status(value: str) -> str:
    if value not in STATUS_META:
        raise AppError("invalid_status", f"未知状态：{value}")
    return value


def normalize_priority(value: Any) -> str:
    if value is None or value == "":
        return "P2"
    if isinstance(value, int):
        mapping = {0: "P0", 1: "P1", 2: "P2", 3: "P3"}
        if value in mapping:
            return mapping[value]
    text = str(value).strip().upper()
    if text.isdigit() and int(text) in (0, 1, 2, 3):
        return f"P{int(text)}"
    if text not in PRIORITY_META:
        raise AppError("invalid_priority", f"未知优先级：{value}（可选 P0~P3）")
    return text
