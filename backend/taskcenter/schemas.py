"""请求体模型（Pydantic v2）。所有写接口都可选带 actor 字段，等价于 X-Actor 请求头。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Body(BaseModel):
    model_config = ConfigDict(extra="ignore")


class MainlineCreate(_Body):
    id: str | None = None
    name: str
    description: str = ""
    color: str = "#3451b2"
    owner: str = ""
    sort_order: int = 0
    actor: str | None = None


class MainlinePatch(_Body):
    name: str | None = None
    description: str | None = None
    color: str | None = None
    owner: str | None = None
    sort_order: int | None = None
    archived: bool | None = None
    actor: str | None = None


class MilestoneCreate(_Body):
    id: str | None = None
    mainline_id: str
    name: str
    description: str = ""
    sort_order: int = 0
    actor: str | None = None


class MilestonePatch(_Body):
    name: str | None = None
    description: str | None = None
    mainline_id: str | None = None
    sort_order: int | None = None
    actor: str | None = None


class SubtaskIn(_Body):
    title: str
    description: str = ""


class TaskCreate(_Body):
    milestone_id: str
    title: str
    id: str | None = None
    description: str = ""
    assignee: str | None = None
    reviewer: str | None = None
    priority: Any = "P2"
    depends_on: list[str] = Field(default_factory=list)
    write_scope: list[str] = Field(default_factory=list)
    refs: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    base_commit: str = ""
    sla_hours: float | None = None
    due_at: str | None = None
    subtasks: list[SubtaskIn] = Field(default_factory=list)
    sort_order: int = 0
    actor: str | None = None


class TaskPatch(_Body):
    title: str | None = None
    description: str | None = None
    assignee: str | None = None
    reviewer: str | None = None
    priority: Any = None
    depends_on: list[str] | None = None
    write_scope: list[str] | None = None
    refs: list[str] | None = None
    tags: list[str] | None = None
    base_commit: str | None = None
    sla_hours: float | None = None
    due_at: str | None = None
    milestone_id: str | None = None
    sort_order: int | None = None
    actor: str | None = None


class TransitionBody(_Body):
    to: str
    note: str = ""
    reason: str = ""
    ref: str | None = None
    actor: str | None = None


class ProgressBody(_Body):
    percent: int | None = Field(default=None, ge=0, le=100)
    message: str = ""
    actor: str | None = None


class CommentBody(_Body):
    message: str
    actor: str | None = None


class SubtaskCreate(_Body):
    title: str
    description: str = ""
    actor: str | None = None


class SubtaskPatch(_Body):
    title: str | None = None
    description: str | None = None
    actor: str | None = None


class SubtaskDone(_Body):
    evidence: str = ""
    note: str = ""
    actor: str | None = None


class SubtaskReopen(_Body):
    note: str = ""
    actor: str | None = None


class AgentRegister(_Body):
    id: str
    name: str
    role: str = "executor"
    kind: str = "ai"
    machine: str = ""
    scheduler: str = ""
    title: str = ""
    note: str = ""
    actor: str | None = None


class HeartbeatBody(_Body):
    status: str | None = None
    current_task_id: str | None = None
    note: str | None = None
    actor: str | None = None
