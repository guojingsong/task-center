"""默认执行体与空库兜底种子。"""
from __future__ import annotations

from . import domain as D, service as S
from .broker import EventBroker
from .db import Database

# (id, name, role, kind, machine, scheduler, title, note)
DEFAULT_AGENTS: list[tuple[str, str, str, str, str, str, str, str]] = [
    ("W1", "W1 值守巡检", "owner", "ai", "本机 TTT002（L:）", "workbuddy", "主控 / 值守巡检", "编包、派工、验收与任务中枢维护"),
    ("owner", "Owner", "owner", "human", "—", "manual", "项目所有者", "最终拍板：方案审定、争议裁决"),
    ("W2", "W2 独立复核巡检", "reviewer", "ai", "移动云电脑（Z:）", "workbuddy", "独立验收人", "独立复核与验收判定"),
    ("W3", "W3 腾讯云待命", "executor", "ai", "腾讯云 tccloud", "inbox", "待命执行体", "按任务书投递执行"),
    ("mavis-1", "马维斯 1 号", "executor", "ai", "本机 TTT002", "marvis", "执行体 · 网关线", "M1 网关线执行"),
    ("mavis-2", "马维斯 2 号", "executor", "ai", "本机 TTT002", "marvis", "执行体 · 观测线", "M2 观测线执行"),
    ("mavis-3", "马维斯 3 号", "executor", "ai", "本机 TTT002", "marvis", "执行体 · 契约线", "M3 契约线执行"),
    ("mavis-4", "马维斯 4 号", "executor", "ai", "移动云电脑（Z:）", "marvis", "执行体 · 核验线", "云电脑定时任务待建（roster pending）"),
    ("mavis-5", "马维斯 5 号", "executor", "ai", "移动云电脑（Z:）", "marvis", "执行体 · 核验线", "云电脑定时任务待建（roster pending）"),
    ("mavis-6", "马维斯 6 号", "executor", "ai", "移动云电脑（Z:）", "marvis", "执行体 · 深筛线", "云电脑定时任务待建（roster pending）"),
]


def seed_agents(db: Database, broker: EventBroker | None = None) -> int:
    """补齐默认执行体（已存在的跳过），返回新增数量。"""
    created = 0
    for agent_id, name, role, kind, machine, scheduler, title, note in DEFAULT_AGENTS:
        with db.read() as conn:
            exists = conn.execute("SELECT 1 FROM agents WHERE id=?", (agent_id,)).fetchone()
        if exists:
            continue
        S.register_agent(db, broker, "W1", id=agent_id, name=name, role=role, kind=kind, machine=machine, scheduler=scheduler, title=title, note=note)
        created += 1
    return created


def ensure_starter(db: Database, broker: EventBroker | None = None) -> None:
    """空库兜底：至少有一条主线和一个里程碑，保证界面可用。"""
    seed_agents(db, broker)
    with db.read() as conn:
        has_agent = conn.execute("SELECT 1 FROM agents WHERE id='W1'").fetchone()
        has_mainline = conn.execute("SELECT 1 FROM mainlines LIMIT 1").fetchone()
    if not has_agent:
        return
    if not has_mainline:
        ml = S.create_mainline(db, broker, "W1", id="ML-01", name="默认主线", description="空库自动创建，可在界面或导入脚本中替换", color="#3451b2", owner="W1")
        S.create_milestone(db, broker, "W1", id="MS-01", mainline_id=ml["id"], name="待规划", description="把下一轮工作包拆到这里")
