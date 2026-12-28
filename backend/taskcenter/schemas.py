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
    category: str = "meta"
    depends_on: list[str] = Field(default_factory=list)
    write_scope: list[str] = Field(default_factory=list)
    refs: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    base_commit: str = ""
    sla_hours: float | None = None
    due_at: str | None = None
    usage: dict[str, Any] | None = None
    subtasks: list[SubtaskIn] = Field(default_factory=list)
    sort_order: int = 0
    actor: str | None = None


class TaskPatch(_Body):
    title: str | None = None
    description: str | None = None
    assignee: str | None = None
    reviewer: str | None = None
    priority: Any = None
    category: str | None = None
    depends_on: list[str] | None = None
    write_scope: list[str] | None = None
    refs: list[str] | None = None
    tags: list[str] | None = None
    base_commit: str | None = None
    sla_hours: float | None = None
    due_at: str | None = None
    usage: dict[str, Any] | None = None
    milestone_id: str | None = None
    sort_order: int | None = None
    actor: str | None = None


class TransitionBody(_Body):
    to: str
    note: str = ""
    reason: str = ""
    ref: str | None = None
    expected_version: int | None = None
    idempotency_key: str | None = None
    actor: str | None = None


class HandoffBody(_Body):
    """控制权转移（P-60 / A5）：to 必填，reason 必填，note 可选。"""

    to: str
    reason: str
    note: str = ""
    actor: str | None = None


class ReapBody(_Body):
    """显式回收（P-04 / A7）：释放离线负责人的占卡，默认不允许回收仍在线负责人的任务。"""

    reason: str = ""
    force: bool = False
    actor: str | None = None


class HubSyncBody(_Body):
    """V2 任务中枢对齐（hub sync）：可选 actor（等价 X-Actor，仅 owner 可触发）。"""

    actor: str | None = None


class ProgressBody(_Body):
    percent: int | None = Field(default=None, ge=0, le=100)
    message: str = ""
    usage: dict[str, Any] | None = None
    actor: str | None = None


class CommentBody(_Body):
    message: str
    kind: str = "comment"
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
    tests: dict[str, Any] | None = None
    actor: str | None = None


class SubtaskReopen(_Body):
    note: str = ""
    actor: str | None = None


class ImprovementTaskBody(_Body):
    """把改进点转为任务时的可选覆盖（默认落在 MS-IMPROVE 里程碑、P1/P2）。"""

    milestone_id: str | None = None
    assignee: str | None = None
    reviewer: str | None = None
    priority: Any = None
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


class MachinePatch(_Body):
    """执行体规则管理：机器设定局部更新（仅主控 / Owner）。"""

    code: str | None = None
    name: str | None = None
    role: str | None = None
    os: str | None = None
    python_path: str | None = None
    repo_path: str | None = None
    shared_dir: str | None = None
    drive_map: str | None = None
    ssh_access: str | None = None
    public_net: str | None = None
    github_use: str | None = None
    scheduler_note: str | None = None
    notes: str | None = None
    actor: str | None = None


class SlotPatch(_Body):
    """执行体规则管理：槽位设定局部更新（仅主控 / Owner）。"""

    agent_id: str | None = None
    name: str | None = None
    machine_id: str | None = None
    kind: str | None = None
    scheduler: str | None = None
    trigger_text: str | None = None
    title: str | None = None
    duties: str | None = None
    traits: str | None = None
    prompt_source: str | None = None
    prompt_file: str | None = None
    trigger_minutes: str | None = None
    rrule: str | None = None
    task_count: int | None = None
    schedule_state: str | None = None
    actor: str | None = None


class GlobalRulesBody(_Body):
    """执行体规则管理：全局红线文本（仅主控 / Owner）。"""

    rules: str = ""
    actor: str | None = None


class PromptWriteBody(_Body):
    """执行体规则管理：写入托管提示词（text 省略则按当前设定重新合成；kind=prompt|schedule）。"""

    text: str | None = None
    kind: str = "prompt"
    actor: str | None = None


class TriggerBody(_Body):
    """触发调用：执行一个预设或自定义消息（仅主控 / Owner）。"""

    preset: str | None = None
    target: str | None = None
    text: str | None = None
    wb_model: str | None = None
    actor: str | None = None


class TimerActionBody(_Body):
    """定时任务开关：pause / resume / pause_all / resume_all（仅主控 / Owner）。"""

    action: str = ""
    ids: list[str] | None = None
    actor: str | None = None
