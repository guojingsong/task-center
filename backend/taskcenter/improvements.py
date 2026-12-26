"""AI 知识改进点：来自 meta/patterns 模式卡的可借鉴做法目录（静态快照 + 关联任务）。

目录由 ``scripts/build_improvements.py`` 从 V2 仓 ``meta/patterns/P-*.md`` 生成并随后端发布；
运行期只读快照，不依赖 W3 上是否存在 meta/ 目录。改进点与任务的关联走任务标签：
``tags`` 含改进点编号（如 ``A1``）或 ``improvement:<编号>`` 即视为关联。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import domain as D
from . import service as S
from .broker import EventBroker
from .db import Database

CATALOG_PATH = Path(__file__).with_name("improvements.json")
LINK_TAG_PREFIX = "improvement:"
IMPROVEMENT_MILESTONE_ID = "MS-IMPROVE"

STATUS_META: dict[str, dict[str, str]] = {
    "open": {"label": "待评估", "color": "#64748b"},
    "adopted": {"label": "已采纳 · 实施中", "color": "#d97706"},
    "implemented": {"label": "已落地", "color": "#16a34a"},
}
STATUS_ORDER = ["open", "adopted", "implemented"]

GROUP_META: dict[str, dict[str, str]] = {
    "high": {"label": "优先改进", "desc": "按优先级排序的第一批（A1~A7）"},
    "low": {"label": "低优先", "desc": "先记录、未排期（B1~B3）"},
}
GROUP_ORDER = ["high", "low"]


def load_catalog() -> dict[str, Any]:
    if not CATALOG_PATH.is_file():
        return {"generated_at": None, "source": {}, "items": [], "aligned": [], "usage": [], "process": {}}
    try:
        return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"generated_at": None, "source": {}, "items": [], "aligned": [], "usage": [], "process": {}}


def _tags(value: Any) -> list[str]:
    return S._clean_list(S._j(value, []))


def _is_linked(tags: list[str], item_id: str) -> bool:
    return item_id in tags or f"{LINK_TAG_PREFIX}{item_id}" in tags


def _linked_tasks(conn, item_id: str) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT id, title, status, priority, assignee, category, tags FROM tasks ORDER BY id").fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        if not _is_linked(_tags(r["tags"]), item_id):
            continue
        sm = D.STATUS_META.get(r["status"], {"label": r["status"], "color": "#64748b"})
        cm = D.CATEGORY_META.get(r["category"] or D.META_CATEGORY, {})
        out.append(
            {
                "id": r["id"],
                "title": r["title"],
                "status": r["status"],
                "status_label": sm["label"],
                "status_color": sm["color"],
                "priority": r["priority"],
                "assignee": r["assignee"],
                "category": r["category"] or D.META_CATEGORY,
                "category_label": cm.get("label", r["category"] or ""),
            }
        )
    return out


def _decorate(item: dict[str, Any], linked: list[dict[str, Any]]) -> dict[str, Any]:
    sm = STATUS_META.get(item.get("status") or "open", STATUS_META["open"])
    gm = GROUP_META.get(item.get("group") or "high", GROUP_META["high"])
    pm = D.PRIORITY_META.get(item.get("priority") or "P2", {"label": item.get("priority") or "P2", "color": "#64748b"})
    cat = item.get("category") or D.META_CATEGORY
    cm = D.CATEGORY_META.get(cat, {"label": cat, "color": "#64748b"})
    return {
        **item,
        "status_label": sm["label"],
        "status_color": sm["color"],
        "group_label": gm["label"],
        "priority_label": pm["label"],
        "priority_color": pm["color"],
        "category_label": cm["label"],
        "category_color": cm["color"],
        "linked_tasks": linked,
    }


def _matches(item: dict[str, Any], q: str) -> bool:
    if not q:
        return True
    hay = " ".join(
        [
            str(item.get("id", "")),
            str(item.get("title", "")),
            str(item.get("approach", "")),
            str(item.get("current", "")),
            str(item.get("suggestion", "")),
            " ".join(item.get("cards") or []),
            " ".join(str(c.get("title", "")) for c in item.get("card_meta") or []),
        ]
    ).lower()
    return q.lower() in hay


def get_improvements(db: Database, *, status: str | None = None, group: str | None = None, q: str | None = None) -> dict[str, Any]:
    catalog = load_catalog()
    status = (status or "").strip().lower() or None
    group = (group or "").strip().lower() or None
    q = (q or "").strip()
    if status and status not in STATUS_META:
        raise S.AppError_("invalid_status", f"未知改进点状态：{status}（可选 open / adopted / implemented）", 422)
    if group and group not in GROUP_META:
        raise S.AppError_("invalid_group", f"未知分组：{group}（可选 high / low）", 422)

    with db.read() as conn:
        items = [_decorate(it, _linked_tasks(conn, str(it.get("id", "")))) for it in catalog.get("items", [])]

    by_status = {k: 0 for k in STATUS_ORDER}
    by_group = {k: 0 for k in GROUP_ORDER}
    for it in items:
        by_status[it.get("status") or "open"] = by_status.get(it.get("status") or "open", 0) + 1
        by_group[it.get("group") or "high"] = by_group.get(it.get("group") or "high", 0) + 1

    filtered = [
        it
        for it in items
        if (not status or (it.get("status") or "open") == status)
        and (not group or (it.get("group") or "high") == group)
        and _matches(it, q)
    ]

    return {
        "generated_at": catalog.get("generated_at"),
        "source": catalog.get("source") or {},
        "summary": {
            "total": len(items),
            "filtered": len(filtered),
            "high": by_group.get("high", 0),
            "low": by_group.get("low", 0),
            "by_status": by_status,
            "implemented": by_status.get("implemented", 0),
            "adopted": by_status.get("adopted", 0),
            "open": by_status.get("open", 0),
            "linked": sum(1 for it in items if it.get("linked_tasks")),
            "decision_required": sum(1 for it in items if it.get("decision")),
        },
        "statuses": [{"value": k, **STATUS_META[k], "count": by_status.get(k, 0)} for k in STATUS_ORDER],
        "groups": [{"value": k, **GROUP_META[k], "count": by_group.get(k, 0)} for k in GROUP_ORDER],
        "items": filtered,
        "aligned": catalog.get("aligned") or [],
        "usage": catalog.get("usage") or [],
        "process": catalog.get("process") or {},
    }


def get_improvement(db: Database, improvement_id: str) -> dict[str, Any]:
    iid = (improvement_id or "").strip().upper()
    catalog = load_catalog()
    item = next((x for x in catalog.get("items", []) if str(x.get("id", "")).upper() == iid), None)
    if not item:
        raise S.AppError_("improvement_not_found", f"改进点不存在：{improvement_id}", 404)
    with db.read() as conn:
        linked = _linked_tasks(conn, str(item.get("id", "")))
    return _decorate(item, linked)


def _ensure_improvement_milestone(db: Database, broker: EventBroker | None, actor_id: str | None) -> str:
    """改进点任务的默认落脚里程碑：优先沿用 MS-IMPROVE，否则挂到任务中枢主线（ML-HUB）下新建一个。"""
    with db.read() as conn:
        if conn.execute("SELECT 1 FROM milestones WHERE id=?", (IMPROVEMENT_MILESTONE_ID,)).fetchone():
            return IMPROVEMENT_MILESTONE_ID
        ml = conn.execute("SELECT id FROM mainlines WHERE id='ML-HUB' AND archived=0").fetchone()
        if not ml:
            ml = conn.execute("SELECT id FROM mainlines WHERE archived=0 ORDER BY sort_order, id LIMIT 1").fetchone()
    if not ml:
        raise S.AppError_("milestone_required", "尚无可用主线：请指定 milestone_id，或先创建主线 / 里程碑", 409)
    S.create_milestone(
        db,
        broker,
        actor_id,
        id=IMPROVEMENT_MILESTONE_ID,
        mainline_id=ml["id"],
        name="改进点落地（AI 知识模式卡）",
        description="由「改进点」页把模式卡改进点转为任务后落入的里程碑；来源 meta/patterns。",
    )
    return IMPROVEMENT_MILESTONE_ID


def create_task_for_improvement(
    db: Database,
    broker: EventBroker | None,
    actor_id: str | None,
    improvement_id: str,
    *,
    milestone_id: str | None = None,
    assignee: str | None = None,
    reviewer: str | None = None,
    priority: str | None = None,
) -> dict[str, Any]:
    """把改进点转为任务中心任务；已关联任务时幂等返回既有任务（created=false）。"""
    iid = (improvement_id or "").strip().upper()
    catalog = load_catalog()
    item = next((x for x in catalog.get("items", []) if str(x.get("id", "")).upper() == iid), None)
    if not item:
        raise S.AppError_("improvement_not_found", f"改进点不存在：{improvement_id}", 404)

    with db.read() as conn:
        existing_id = None
        for r in conn.execute("SELECT id, tags FROM tasks ORDER BY id").fetchall():
            if _is_linked(_tags(r["tags"]), str(item["id"])):
                existing_id = r["id"]
                break
        linked = _linked_tasks(conn, str(item["id"]))
    if existing_id:
        detail = S.get_task_detail(db, existing_id)
        return {"created": False, "task": detail["task"], "improvement": _decorate(item, linked)}

    ms_id = S._clean_str(milestone_id) or _ensure_improvement_milestone(db, broker, actor_id)
    cards = list(item.get("cards") or [])
    lines = [
        f"来源：AI 知识改进点 {item['id']}（模式卡 {'、'.join(cards) or '—'}；meta/patterns）",
        "",
        f"【做法】{item.get('approach') or ''}",
        f"【当前情况】{item.get('current') or ''}",
        f"【建议改法】{item.get('suggestion') or ''}",
    ]
    if item.get("decision"):
        lines += ["", f"【待拍板】{item['decision']}"]
    prio = priority or ("P1" if item.get("group") == "high" else "P2")
    detail = S.create_task(
        db,
        broker,
        actor_id,
        milestone_id=ms_id,
        title=f"{item['id']} {item.get('title') or ''}".strip(),
        description="\n".join(lines),
        assignee=assignee,
        reviewer=reviewer,
        priority=prio,
        category=item.get("category") or D.META_CATEGORY,
        refs=cards,
        tags=["improvement", str(item["id"])],
    )
    with db.read() as conn:
        linked = _linked_tasks(conn, str(item["id"]))
    return {"created": True, "task": detail["task"], "improvement": _decorate(item, linked)}
