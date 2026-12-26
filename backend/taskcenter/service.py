"""领域服务层：任务中心所有读写都经此处。

约定：
  * 每个会改变状态/内容的操作都在同一事务里追写一条 events（append-only），
    事务提交后再 publish 到 SSE（broker），保证"库里有、界面即时见"。
  * 任务状态只能通过 transition_task 迁移；不接受直接改 status。
  * 验收项（subtask）全部完成是「提交验收」的前置条件；任务进度有验收项时由
    完成比例自动计算，没有验收项时才允许手工上报进度。
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Iterable

from . import domain as D
from .broker import EventBroker
from .config import Settings
from .db import Database

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,47}$")
HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace(" ", "T"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt
    except Exception:
        return None


def _j(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def _clean_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def _clean_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = re.split(r"[\n,，;；]+", value)
    if not isinstance(value, Iterable):
        return []
    out: list[str] = []
    for item in value:
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def _validate_id(value: str, kind: str) -> str:
    text = _clean_str(value)
    if not ID_RE.match(text):
        raise AppError_("invalid_id", f"{kind}编号不合法：{value!r}（2~48 位，字母数字开头，可含 . _ -）", 422)
    return text


def AppError_(code: str, message: str, status: int = 400, detail: Any = None) -> D.AppError:
    return D.AppError(code, message, status, detail)


def _iso_or_none(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.astimezone()
    return value.isoformat(timespec="seconds")


def _priority(value: Any) -> str:
    try:
        return D.normalize_priority(value)
    except D.AppError as exc:
        raise AppError_(exc.code, exc.message, 422) from exc


# ---------------------------------------------------------------------------
# 行转换
# ---------------------------------------------------------------------------
TASK_JSON_FIELDS = ("depends_on", "write_scope", "refs", "tags")


def _task_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    for key in TASK_JSON_FIELDS:
        d[key] = _j(d.get(key), [])
    return d


def _event_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    d["data"] = _j(d.get("data"), {})
    return d


def _event_to_payload(ev: dict[str, Any]) -> dict[str, Any]:
    """SSE 推送用的紧凑事件体。"""
    return {
        "seq": ev["seq"],
        "ts": ev["ts"],
        "type": ev["type"],
        "entity_type": ev["entity_type"],
        "entity_id": ev["entity_id"],
        "task_id": ev.get("task_id"),
        "actor": ev.get("actor"),
        "from_status": ev.get("from_status"),
        "to_status": ev.get("to_status"),
        "message": ev.get("message") or "",
        "data": ev.get("data") or {},
    }


def _append_event(
    conn: sqlite3.Connection,
    *,
    type: str,
    entity_type: str,
    entity_id: str,
    task_id: str | None = None,
    actor: str = "system",
    from_status: str | None = None,
    to_status: str | None = None,
    message: str = "",
    data: dict[str, Any] | None = None,
    ts: str | None = None,
) -> dict[str, Any]:
    ts = ts or now_iso()
    cur = conn.execute(
        "INSERT INTO events(ts, type, entity_type, entity_id, task_id, actor, from_status, to_status, message, data)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (ts, type, entity_type, entity_id, task_id, actor, from_status, to_status, message, json.dumps(data or {}, ensure_ascii=False)),
    )
    row = conn.execute("SELECT * FROM events WHERE seq=?", (cur.lastrowid,)).fetchone()
    return _event_dict(row)


def _publish(broker: EventBroker | None, ev: dict[str, Any]) -> None:
    if broker is not None:
        broker.publish(_event_to_payload(ev))


def _agent_public(row: sqlite3.Row | dict[str, Any], settings: Settings, now: datetime | None = None) -> dict[str, Any]:
    d = dict(row)
    now = now or datetime.now().astimezone()
    hb = parse_dt(d.get("last_heartbeat_at"))
    online = bool(hb and (now - hb).total_seconds() <= settings.heartbeat_ttl)
    d["online"] = online
    d["role_label"] = D.AGENT_ROLE_LABELS.get(d.get("role", ""), d.get("role", ""))
    d["last_heartbeat_age_s"] = round((now - hb).total_seconds()) if hb else None
    return d


def _get_agent(conn: sqlite3.Connection, agent_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    return dict(row) if row else None


def _require_actor(conn: sqlite3.Connection, actor_id: str | None, *, allow_bootstrap: bool = False) -> dict[str, Any]:
    actor_id = _clean_str(actor_id)
    if not actor_id:
        raise AppError_("actor_required", "写操作必须提供操作者：请求头 X-Actor 或 body.actor", 400)
    agent = _get_agent(conn, actor_id)
    if not agent:
        # 空库引导：尚无任何执行体时，允许 W1 登记首批执行体（含自身）
        if allow_bootstrap and actor_id in ("W1", "system") and conn.execute("SELECT COUNT(*) AS n FROM agents").fetchone()["n"] == 0:
            return {"id": actor_id, "name": "bootstrap", "role": "owner", "kind": "system"}
        raise AppError_("unknown_actor", f"未登记的操作者：{actor_id}", 403)
    return agent


def _require_owner(actor: dict[str, Any], what: str = "该操作") -> None:
    if actor.get("role") != "owner":
        raise AppError_("forbidden", f"身份 {actor['id']}（{actor.get('role_label') or actor.get('role')}）无权执行：{what}（仅主控 / Owner）", 403)


def _require_assignee_or_owner(actor: dict[str, Any], task: dict[str, Any], what: str) -> None:
    if actor.get("role") == "owner" or task.get("assignee") == actor.get("id"):
        return
    raise AppError_("forbidden", f"身份 {actor['id']} 无权执行：{what}（仅负责人 {task.get('assignee') or '未指派'} 或主控）", 403)


def _touch_agent(conn: sqlite3.Connection, actor_id: str, ts: str) -> None:
    conn.execute("UPDATE agents SET last_heartbeat_at=? WHERE id=?", (ts, actor_id))


def _get_task_row(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        raise AppError_("task_not_found", f"任务不存在：{task_id}", 404)
    return _task_row(row)


def _get_subtask_row(conn: sqlite3.Connection, subtask_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM subtasks WHERE id=?", (subtask_id,)).fetchone()
    if not row:
        raise AppError_("subtask_not_found", f"验收项不存在：{subtask_id}", 404)
    return dict(row)


def _ensure_task(conn: sqlite3.Connection, task_id: str) -> None:
    if not conn.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
        raise AppError_("task_not_found", f"任务不存在：{task_id}", 404)


def _ensure_agent_exists(conn: sqlite3.Connection, agent_id: str | None, field: str) -> None:
    if agent_id and not conn.execute("SELECT 1 FROM agents WHERE id=?", (agent_id,)).fetchone():
        raise AppError_("unknown_agent", f"{field} 指向未登记的执行体：{agent_id}", 422)


def _ensure_milestone(conn: sqlite3.Connection, milestone_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM milestones WHERE id=?", (milestone_id,)).fetchone()
    if not row:
        raise AppError_("milestone_not_found", f"里程碑不存在：{milestone_id}", 404)
    return dict(row)


def _ensure_mainline(conn: sqlite3.Connection, mainline_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM mainlines WHERE id=?", (mainline_id,)).fetchone()
    if not row:
        raise AppError_("mainline_not_found", f"主线不存在：{mainline_id}", 404)
    return dict(row)


def _check_dependency_cycle(conn: sqlite3.Connection, task_id: str, depends_on: list[str]) -> None:
    if not depends_on:
        return
    rows = conn.execute("SELECT id, depends_on FROM tasks").fetchall()
    graph = {r["id"]: _j(r["depends_on"], []) for r in rows}
    graph[task_id] = list(depends_on)
    stack = list(depends_on)
    seen: set[str] = set()
    while stack:
        cur = stack.pop()
        if cur == task_id:
            raise AppError_("dependency_cycle", f"依赖关系成环：{task_id} → … → {task_id}", 422)
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(graph.get(cur, []))


def _recompute_task_progress(conn: sqlite3.Connection, task_id: str, ts: str, touch_progress: bool = True) -> tuple[int, int, int]:
    rows = conn.execute("SELECT status FROM subtasks WHERE task_id=?", (task_id,)).fetchall()
    total = len(rows)
    done = sum(1 for r in rows if r["status"] == "done")
    if total:
        progress = round(done / total * 100)
        if touch_progress:
            conn.execute(
                "UPDATE tasks SET progress=?, last_progress_at=?, updated_at=?, version=version+1 WHERE id=?",
                (progress, ts, ts, task_id),
            )
        else:
            conn.execute("UPDATE tasks SET progress=?, updated_at=?, version=version+1 WHERE id=?", (progress, ts, task_id))
    elif touch_progress:
        conn.execute("UPDATE tasks SET last_progress_at=?, updated_at=?, version=version+1 WHERE id=?", (ts, ts, task_id))
    return total, done, progress


# ---------------------------------------------------------------------------
# 序列化：验收项 / 任务节点 / 容器统计 / 详情
# ---------------------------------------------------------------------------
def _subtask_node(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    return {
        "uid": f"subtask:{d['id']}",
        "type": "subtask",
        "id": d["id"],
        "task_id": d["task_id"],
        "title": d["title"],
        "description": d.get("description") or "",
        "status": d["status"],
        "done": d["status"] == "done",
        "evidence": d.get("evidence") or "",
        "done_at": d.get("done_at"),
        "done_by": d.get("done_by"),
        "sort_order": d.get("sort_order", 0),
    }


def _task_node(
    row: dict[str, Any],
    subs: list[dict[str, Any]],
    agents: dict[str, str],
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    sm = D.STATUS_META.get(row["status"], {"label": row["status"], "color": "#64748b"})
    pm = D.PRIORITY_META.get(row["priority"], {"label": row["priority"], "color": "#64748b"})
    total = len(subs)
    done = sum(1 for s in subs if s["status"] == "done")
    progress = round(done / total * 100) if total else int(row.get("progress") or 0)
    return {
        "uid": f"task:{row['id']}",
        "type": "task",
        "id": row["id"],
        "milestone_id": row["milestone_id"],
        "title": row["title"],
        "description": row.get("description") or "",
        "status": row["status"],
        "status_label": sm["label"],
        "status_color": sm["color"],
        "priority": row["priority"],
        "priority_label": pm["label"],
        "priority_color": pm["color"],
        "assignee": row.get("assignee"),
        "assignee_name": agents.get(row.get("assignee") or "", row.get("assignee") or ""),
        "reviewer": row.get("reviewer"),
        "reviewer_name": agents.get(row.get("reviewer") or "", row.get("reviewer") or ""),
        "depends_on": row["depends_on"],
        "write_scope": row["write_scope"],
        "refs": row["refs"],
        "tags": row["tags"],
        "base_commit": row.get("base_commit") or "",
        "sla_hours": row.get("sla_hours"),
        "due_at": row.get("due_at"),
        "progress": progress,
        "subtask_total": total,
        "subtask_done": done,
        "started_at": row.get("started_at"),
        "submitted_at": row.get("submitted_at"),
        "accepted_at": row.get("accepted_at"),
        "done_at": row.get("done_at"),
        "last_progress_at": row.get("last_progress_at"),
        "blocked_reason": row.get("blocked_reason") or "",
        "reject_reason": row.get("reject_reason") or "",
        "version": row.get("version", 1),
        "source": row.get("source") or "",
        "created_at": row["created_at"],
        "created_by": row.get("created_by") or "",
        "updated_at": row["updated_at"],
        "children": [_subtask_node(s) for s in subs] if children is None else children,
    }


def _container_stats(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {s: 0 for s in D.STATUS_ORDER}
    total = 0
    prog_sum = 0
    n = 0
    for t in tasks:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
        total += 1
        if t["status"] != D.CANCELLED:
            n += 1
            prog_sum += t["progress"]
    progress = round(prog_sum / n) if n else 0
    if counts[D.BLOCKED]:
        health = "blocked"
    elif counts[D.REVIEW]:
        health = "review"
    elif counts[D.STARTED]:
        health = "active"
    elif total and counts[D.DONE] == n and n:
        health = "done"
    else:
        health = "planned"
    return {"total": total, "counts": counts, "progress": progress, "health": health}


def _load_agents_map(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM agents").fetchall()}


def _build_tree_conn(conn: sqlite3.Connection) -> dict[str, Any]:
    agents = _load_agents_map(conn)
    mainlines = [dict(r) for r in conn.execute("SELECT * FROM mainlines WHERE archived=0 ORDER BY sort_order, created_at, id").fetchall()]
    milestones = [dict(r) for r in conn.execute("SELECT * FROM milestones ORDER BY sort_order, created_at, id").fetchall()]
    task_rows = [_task_row(r) for r in conn.execute("SELECT * FROM tasks ORDER BY sort_order, created_at, id").fetchall()]
    sub_rows = [dict(r) for r in conn.execute("SELECT * FROM subtasks ORDER BY sort_order, created_at, id").fetchall()]

    subs_by_task: dict[str, list[dict[str, Any]]] = {}
    for s in sub_rows:
        subs_by_task.setdefault(s["task_id"], []).append(s)

    task_nodes = {t["id"]: _task_node(t, subs_by_task.get(t["id"], []), agents) for t in task_rows}
    tasks_by_ms: dict[str, list[dict[str, Any]]] = {}
    for t in task_rows:
        tasks_by_ms.setdefault(t["milestone_id"], []).append(task_nodes[t["id"]])

    ms_by_mainline: dict[str, list[dict[str, Any]]] = {}
    for m in milestones:
        tnodes = tasks_by_ms.get(m["id"], [])
        stats = _container_stats(tnodes)
        ms_by_mainline.setdefault(m["mainline_id"], []).append(
            {
                "uid": f"milestone:{m['id']}",
                "type": "milestone",
                "id": m["id"],
                "mainline_id": m["mainline_id"],
                "name": m["name"],
                "description": m["description"],
                "sort_order": m["sort_order"],
                "created_at": m["created_at"],
                "updated_at": m["updated_at"],
                "stats": stats,
                "progress": stats["progress"],
                "health": stats["health"],
                "children": tnodes,
            }
        )

    out_mainlines = []
    for ml in mainlines:
        m_nodes = ms_by_mainline.get(ml["id"], [])
        all_tasks = [t for m in m_nodes for t in m["children"]]
        stats = _container_stats(all_tasks)
        out_mainlines.append(
            {
                "uid": f"mainline:{ml['id']}",
                "type": "mainline",
                "id": ml["id"],
                "name": ml["name"],
                "description": ml["description"],
                "color": ml["color"],
                "owner": ml["owner"],
                "sort_order": ml["sort_order"],
                "created_at": ml["created_at"],
                "updated_at": ml["updated_at"],
                "stats": stats,
                "progress": stats["progress"],
                "health": stats["health"],
                "children": m_nodes,
            }
        )
    return {"generated_at": now_iso(), "mainlines": out_mainlines}


def _prune_tree(tree: dict[str, Any], status: str | None, assignee: str | None, q: str | None) -> dict[str, Any]:
    """按筛选条件裁剪：任务命中才保留，容器无子项则裁掉。"""
    ql = (q or "").strip().lower()

    def match_task(t: dict[str, Any]) -> bool:
        if status and status != "all" and t["status"] != status:
            return False
        if assignee and assignee != "all" and t["assignee"] != assignee:
            return False
        if ql:
            hay = " ".join(
                [t["id"], t["title"], t.get("description") or "", t.get("assignee") or "", t.get("assignee_name") or "", " ".join(t.get("tags") or [])]
            ).lower()
            if ql not in hay:
                return False
        return True

    if not (status not in (None, "all") or assignee not in (None, "all") or ql):
        return tree

    mainlines = []
    for ml in tree["mainlines"]:
        milestones = []
        ml_tasks = []
        for ms in ml["children"]:
            tasks = [t for t in ms["children"] if match_task(t)]
            if not tasks:
                continue
            stats = _container_stats(tasks)
            milestones.append({**ms, "children": tasks, "stats": stats, "progress": stats["progress"], "health": stats["health"]})
            ml_tasks.extend(tasks)
        if not milestones:
            continue
        stats = _container_stats(ml_tasks)
        mainlines.append({**ml, "children": milestones, "stats": stats, "progress": stats["progress"], "health": stats["health"]})
    return {**tree, "mainlines": mainlines}


def _detail_conn(conn: sqlite3.Connection, task_id: str, *, events_limit: int = 120) -> dict[str, Any]:
    row = _get_task_row(conn, task_id)
    agents = _load_agents_map(conn)
    subs = [dict(r) for r in conn.execute("SELECT * FROM subtasks WHERE task_id=? ORDER BY sort_order, created_at, id", (task_id,)).fetchall()]
    node = _task_node(row, subs, agents)
    events_rows = conn.execute("SELECT * FROM events WHERE task_id=? ORDER BY seq DESC LIMIT ?", (task_id, events_limit)).fetchall()
    events = [_event_dict(r) for r in reversed(events_rows)]
    ms = conn.execute("SELECT * FROM milestones WHERE id=?", (row["milestone_id"],)).fetchone()
    ml = conn.execute("SELECT * FROM mainlines WHERE id=?", (ms["mainline_id"],)).fetchone() if ms else None

    def brief(tid: str) -> dict[str, Any] | None:
        r = conn.execute("SELECT id, title, status, assignee FROM tasks WHERE id=?", (tid,)).fetchone()
        if not r:
            return None
        return {"id": r["id"], "title": r["title"], "status": r["status"], "status_label": D.STATUS_META.get(r["status"], {}).get("label", r["status"]), "assignee": r["assignee"]}

    dependents = []
    for r in conn.execute("SELECT * FROM tasks ORDER BY id").fetchall():
        if task_id in _j(r["depends_on"], []):
            dependents.append(brief(r["id"]))

    action_events: list[dict[str, Any]] = []
    for r in conn.execute("SELECT * FROM events WHERE (task_id=? OR (entity_type='subtask' AND task_id=?)) ORDER BY seq DESC LIMIT 200", (task_id, task_id)).fetchall():
        ev = _event_dict(r)
        action_events.append(ev)

    return {
        "task": node,
        "mainline": {"id": ml["id"], "name": ml["name"], "color": ml["color"]} if ml else None,
        "milestone": {"id": ms["id"], "name": ms["name"]} if ms else None,
        "subtasks": node["children"],
        "depends_on": [b for b in (brief(d) for d in row["depends_on"]) if b],
        "dependents": dependents,
        "events": events,
        "generated_at": now_iso(),
    }


def _detail_and_publish(conn: sqlite3.Connection, broker: EventBroker | None, ev: dict[str, Any], task_id: str) -> dict[str, Any]:
    detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


# ---------------------------------------------------------------------------
# 元信息 / 汇总 / 树 / 列表 / 详情 / 事件
# ---------------------------------------------------------------------------
def get_meta(settings: Settings) -> dict[str, Any]:
    return {
        "version": "2.0.0",
        "node_types": [{"value": t, "label": D.NODE_TYPE_LABELS[t]} for t in D.NODE_TYPES],
        "statuses": [{"value": s, **D.STATUS_META[s]} for s in D.STATUS_ORDER],
        "priorities": [{"value": p, **D.PRIORITY_META[p]} for p in D.PRIORITIES],
        "transitions": D.TRANSITIONS,
        "agent_roles": [{"value": r, "label": D.AGENT_ROLE_LABELS[r]} for r in D.AGENT_ROLES],
        "event_labels": D.EVENT_LABELS,
        "heartbeat_ttl_s": settings.heartbeat_ttl,
        "auth_required": bool(settings.token),
    }


def get_tree(
    db: Database,
    status: str | None = None,
    assignee: str | None = None,
    mainline_id: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    with db.read() as conn:
        tree = _build_tree_conn(conn)
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()["m"]
    if mainline_id and mainline_id != "all":
        tree["mainlines"] = [m for m in tree["mainlines"] if m["id"] == mainline_id]
    tree = _prune_tree(tree, status, assignee, q)
    all_tasks = [t for ml in tree["mainlines"] for ms in ml["children"] for t in ms["children"]]
    tree["stats"] = _container_stats(all_tasks)
    tree["seq"] = seq
    return tree


def list_tasks(
    db: Database,
    status: str | None = None,
    assignee: str | None = None,
    mainline_id: str | None = None,
    milestone_id: str | None = None,
    q: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    tree = get_tree(db, status=status, assignee=assignee, mainline_id=mainline_id, q=q)
    agents = None
    items = []
    for ml in tree["mainlines"]:
        for ms in ml["children"]:
            if milestone_id and ms["id"] != milestone_id:
                continue
            for t in ms["children"]:
                node = {**t, "children": []}
                node["mainline_id"] = ml["id"]
                node["mainline_name"] = ml["name"]
                node["milestone_id"] = ms["id"]
                node["milestone_name"] = ms["name"]
                items.append(node)
    total = len(items)
    items = items[offset : offset + limit]
    return {"total": total, "limit": limit, "offset": offset, "items": items, "_agents": agents}


def get_task_detail(db: Database, task_id: str) -> dict[str, Any]:
    with db.read() as conn:
        return _detail_conn(conn, task_id)


def get_task_events(db: Database, task_id: str, limit: int = 200) -> dict[str, Any]:
    with db.read() as conn:
        _get_task_row(conn, task_id)
        rows = conn.execute("SELECT * FROM events WHERE task_id=? ORDER BY seq ASC LIMIT ?", (task_id, limit)).fetchall()
        return {"task_id": task_id, "events": [_event_dict(r) for r in rows]}


def list_events(db: Database, after_seq: int = 0, limit: int = 100, task_id: str | None = None) -> dict[str, Any]:
    limit = max(1, min(int(limit), 500))
    with db.read() as conn:
        latest = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()["m"]
        if task_id:
            rows = conn.execute("SELECT * FROM events WHERE task_id=? AND seq>? ORDER BY seq ASC LIMIT ?", (task_id, after_seq, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM events WHERE seq>? ORDER BY seq ASC LIMIT ?", (after_seq, limit)).fetchall()
    events = [_event_dict(r) for r in rows]
    return {"seq": latest, "events": events, "count": len(events), "has_more": len(events) == limit}


def list_agents(db: Database, settings: Settings) -> list[dict[str, Any]]:
    now = datetime.now().astimezone()
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM agents ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'reviewer' THEN 1 ELSE 2 END, id").fetchall()
        return [_agent_public(r, settings, now) for r in rows]


def _risks(conn: sqlite3.Connection, settings: Settings, now: datetime) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    rows = conn.execute("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') ORDER BY updated_at").fetchall()
    for r in rows:
        t = _task_row(r)
        base = {"task_id": t["id"], "title": t["title"], "assignee": t.get("assignee"), "status": t["status"]}
        if t["status"] == D.BLOCKED:
            since = parse_dt(t.get("updated_at"))
            risks.append({**base, "code": "blocked", "level": "danger", "since": _iso_or_none(since), "age_hours": round((now - since).total_seconds() / 3600, 1) if since else None, "message": t.get("blocked_reason") or "任务处于阻塞状态"})
        if t["status"] == D.STARTED:
            since = parse_dt(t.get("last_progress_at") or t.get("started_at") or t.get("updated_at"))
            if since and (now - since).total_seconds() > settings.stale_started_hours * 3600:
                risks.append({**base, "code": "stale", "level": "warning", "since": _iso_or_none(since), "age_hours": round((now - since).total_seconds() / 3600, 1), "message": f"进行中超过 {settings.stale_started_hours:g} 小时无进展上报"})
        if t["status"] == D.REVIEW:
            since = parse_dt(t.get("submitted_at") or t.get("updated_at"))
            if since and (now - since).total_seconds() > settings.review_aging_hours * 3600:
                risks.append({**base, "code": "review_aging", "level": "warning", "since": _iso_or_none(since), "age_hours": round((now - since).total_seconds() / 3600, 1), "message": f"待验收超过 {settings.review_aging_hours:g} 小时未判定"})
    order = {"danger": 0, "warning": 1}
    risks.sort(key=lambda x: (order.get(x["level"], 9), -(x.get("age_hours") or 0)))
    return risks


def summary(db: Database, settings: Settings) -> dict[str, Any]:
    now = datetime.now().astimezone()
    with db.read() as conn:
        counts = {s: 0 for s in D.STATUS_ORDER}
        rows = conn.execute("SELECT status, progress, assignee FROM tasks").fetchall()
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        total = len(rows)
        non_cancelled = total - counts[D.CANCELLED]
        done = counts[D.DONE]
        avg_progress = round(sum(r["progress"] for r in rows if r["status"] != D.CANCELLED) / non_cancelled) if non_cancelled else 0
        mainlines = conn.execute("SELECT COUNT(*) AS n FROM mainlines WHERE archived=0").fetchone()["n"]
        milestones = conn.execute("SELECT COUNT(*) AS n FROM milestones").fetchone()["n"]
        subtasks = conn.execute("SELECT COUNT(*) AS n, SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS d FROM subtasks").fetchone()
        agent_rows = conn.execute("SELECT * FROM agents").fetchall()
        agents_public = [_agent_public(r, settings, now) for r in agent_rows]
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()["m"]
        risks = _risks(conn, settings, now)

    by_assignee: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = r["assignee"] or ""
        item = by_assignee.setdefault(key, {"assignee": key, "total": 0, "started": 0, "review": 0, "blocked": 0, "done": 0, "todo": 0, "other": 0})
        item["total"] += 1
        if r["status"] in ("started", "review", "blocked", "done", "todo"):
            item[r["status"]] += 1
        else:
            item["other"] += 1

    return {
        "generated_at": _iso_or_none(now),
        "seq": seq,
        "totals": {
            "mainlines": mainlines,
            "milestones": milestones,
            "tasks": total,
            "subtasks": subtasks["n"] or 0,
            "subtasks_done": subtasks["d"] or 0,
        },
        "by_status": counts,
        "non_cancelled": non_cancelled,
        "done_rate": round(done / non_cancelled * 100) if non_cancelled else 0,
        "avg_progress": avg_progress,
        "wip": counts[D.STARTED] + counts[D.REVIEW] + counts[D.BLOCKED],
        "agents": {
            "total": len(agents_public),
            "online": sum(1 for a in agents_public if a["online"]),
            "items": [{"id": a["id"], "name": a["name"], "role": a["role"], "online": a["online"], "status": a["status"], "current_task_id": a.get("current_task_id"), "last_heartbeat_at": a.get("last_heartbeat_at")} for a in agents_public],
        },
        "by_assignee": sorted(by_assignee.values(), key=lambda x: x["assignee"]),
        "risks": risks,
    }


# ---------------------------------------------------------------------------
# 主线 / 里程碑
# ---------------------------------------------------------------------------
def _auto_id(values: Iterable[str], prefix: str, width: int = 2) -> str:
    pat = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    nums = [int(m.group(1)) for v in values if (m := pat.match(v))]
    return f"{prefix}{str(max(nums) + 1 if nums else 1).zfill(width)}"


def _mainline_node(conn: sqlite3.Connection, mainline_id: str) -> dict[str, Any]:
    tree = _build_tree_conn(conn)
    for ml in tree["mainlines"]:
        if ml["id"] == mainline_id:
            return ml
    raise AppError_("mainline_not_found", f"主线不存在：{mainline_id}", 404)


def create_mainline(
    db: Database,
    broker: EventBroker | None,
    actor_id: str | None,
    *,
    id: str | None = None,
    name: str,
    description: str = "",
    color: str = "#3451b2",
    owner: str = "",
    sort_order: int = 0,
) -> dict[str, Any]:
    ts = now_iso()
    name = _clean_str(name)
    if not name:
        raise AppError_("invalid_name", "主线名称不能为空", 422)
    if not HEX_RE.match(color or ""):
        raise AppError_("invalid_color", "颜色须为 #RGB 或 #RRGGBB", 422)
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _require_owner(actor, "新建主线")
        ids = [r["id"] for r in conn.execute("SELECT id FROM mainlines").fetchall()]
        ml_id = _validate_id(id, "主线") if id else _auto_id(ids, "ML-")
        if ml_id in ids:
            raise AppError_("duplicate_id", f"主线编号已存在：{ml_id}", 409)
        conn.execute(
            "INSERT INTO mainlines(id, name, description, color, owner, sort_order, archived, created_at, updated_at) VALUES(?,?,?,?,?,?,0,?,?)",
            (ml_id, name, _clean_str(description), color, _clean_str(owner) or actor["id"], sort_order, ts, ts),
        )
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(conn, type="mainline.created", entity_type="mainline", entity_id=ml_id, actor=actor["id"], message=f"新建主线「{name}」", data={"name": name}, ts=ts)
        node = _mainline_node(conn, ml_id)
    _publish(broker, ev)
    return node


def update_mainline(
    db: Database,
    broker: EventBroker | None,
    actor_id: str | None,
    mainline_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    color: str | None = None,
    owner: str | None = None,
    sort_order: int | None = None,
    archived: bool | None = None,
) -> dict[str, Any]:
    ts = now_iso()
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _require_owner(actor, "修改主线")
        cur = _ensure_mainline(conn, mainline_id)
        fields: dict[str, Any] = {}
        if name is not None:
            if not _clean_str(name):
                raise AppError_("invalid_name", "主线名称不能为空", 422)
            fields["name"] = _clean_str(name)
        if description is not None:
            fields["description"] = _clean_str(description)
        if color is not None:
            if not HEX_RE.match(color or ""):
                raise AppError_("invalid_color", "颜色须为 #RGB 或 #RRGGBB", 422)
            fields["color"] = color
        if owner is not None:
            _ensure_agent_exists(conn, _clean_str(owner) or None, "owner")
            fields["owner"] = _clean_str(owner)
        if sort_order is not None:
            fields["sort_order"] = int(sort_order)
        if archived is not None:
            fields["archived"] = 1 if archived else 0
        if not fields:
            raise AppError_("empty_update", "没有可更新的字段", 422)
        fields["updated_at"] = ts
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE mainlines SET {sets} WHERE id=?", (*fields.values(), mainline_id))
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(conn, type="mainline.updated", entity_type="mainline", entity_id=mainline_id, actor=actor["id"], message=f"更新主线字段：{', '.join(k for k in fields if k != 'updated_at')}", data={"fields": [k for k in fields if k != "updated_at"]}, ts=ts)
        node = _mainline_node(conn, mainline_id) if not archived else None
        result = node or {**cur, "archived": True}
    _publish(broker, ev)
    return result


def _milestone_node(conn: sqlite3.Connection, milestone_id: str) -> dict[str, Any]:
    tree = _build_tree_conn(conn)
    for ml in tree["mainlines"]:
        for ms in ml["children"]:
            if ms["id"] == milestone_id:
                return ms
    raise AppError_("milestone_not_found", f"里程碑不存在：{milestone_id}", 404)


def create_milestone(
    db: Database,
    broker: EventBroker | None,
    actor_id: str | None,
    *,
    id: str | None = None,
    mainline_id: str,
    name: str,
    description: str = "",
    sort_order: int = 0,
) -> dict[str, Any]:
    ts = now_iso()
    name = _clean_str(name)
    if not name:
        raise AppError_("invalid_name", "里程碑名称不能为空", 422)
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _require_owner(actor, "新建里程碑")
        _ensure_mainline(conn, mainline_id)
        ids = [r["id"] for r in conn.execute("SELECT id FROM milestones").fetchall()]
        ms_id = _validate_id(id, "里程碑") if id else _auto_id(ids, "MS-")
        if ms_id in ids:
            raise AppError_("duplicate_id", f"里程碑编号已存在：{ms_id}", 409)
        conn.execute(
            "INSERT INTO milestones(id, mainline_id, name, description, sort_order, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            (ms_id, mainline_id, name, _clean_str(description), sort_order, ts, ts),
        )
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(conn, type="milestone.created", entity_type="milestone", entity_id=ms_id, actor=actor["id"], message=f"新建里程碑「{name}」", data={"mainline_id": mainline_id, "name": name}, ts=ts)
        node = _milestone_node(conn, ms_id)
    _publish(broker, ev)
    return node


def update_milestone(
    db: Database,
    broker: EventBroker | None,
    actor_id: str | None,
    milestone_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    mainline_id: str | None = None,
    sort_order: int | None = None,
) -> dict[str, Any]:
    ts = now_iso()
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _require_owner(actor, "修改里程碑")
        _ensure_milestone(conn, milestone_id)
        fields: dict[str, Any] = {}
        if name is not None:
            if not _clean_str(name):
                raise AppError_("invalid_name", "里程碑名称不能为空", 422)
            fields["name"] = _clean_str(name)
        if description is not None:
            fields["description"] = _clean_str(description)
        if mainline_id is not None:
            _ensure_mainline(conn, mainline_id)
            fields["mainline_id"] = mainline_id
        if sort_order is not None:
            fields["sort_order"] = int(sort_order)
        if not fields:
            raise AppError_("empty_update", "没有可更新的字段", 422)
        fields["updated_at"] = ts
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE milestones SET {sets} WHERE id=?", (*fields.values(), milestone_id))
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(conn, type="milestone.updated", entity_type="milestone", entity_id=milestone_id, actor=actor["id"], message=f"更新里程碑字段：{', '.join(k for k in fields if k != 'updated_at')}", data={"fields": [k for k in fields if k != "updated_at"]}, ts=ts)
        node = _milestone_node(conn, milestone_id)
    _publish(broker, ev)
    return node


# ---------------------------------------------------------------------------
# 任务 CRUD
# ---------------------------------------------------------------------------
def _auto_task_id(conn: sqlite3.Connection) -> str:
    ids = [r["id"] for r in conn.execute("SELECT id FROM tasks").fetchall()]
    return _auto_id(ids, "T-", 3)


def create_task(
    db: Database,
    broker: EventBroker | None,
    actor_id: str | None,
    *,
    milestone_id: str,
    title: str,
    id: str | None = None,
    description: str = "",
    assignee: str | None = None,
    reviewer: str | None = None,
    priority: Any = "P2",
    depends_on: Any = None,
    write_scope: Any = None,
    refs: Any = None,
    tags: Any = None,
    base_commit: str = "",
    sla_hours: float | None = None,
    due_at: str | None = None,
    subtasks: list[Any] | None = None,
    sort_order: int = 0,
    source: str = "manual",
    created_at: str | None = None,
    created_by: str | None = None,
) -> dict[str, Any]:
    ts = created_at or now_iso()
    title = _clean_str(title)
    if not title:
        raise AppError_("invalid_title", "任务标题不能为空", 422)
    prio = _priority(priority)
    deps = _clean_list(depends_on)
    scope = _clean_list(write_scope)
    ref_list = _clean_list(refs)
    tag_list = _clean_list(tags)
    assignee = _clean_str(assignee) or None
    reviewer = _clean_str(reviewer) or None

    with db.write() as conn:
        if actor_id is None and source == "import":
            actor: dict[str, Any] = {"id": "system", "role": "owner"}
        else:
            actor = _require_actor(conn, actor_id)
            _require_owner(actor, "新建任务")
        _ensure_milestone(conn, milestone_id)
        ids = [r["id"] for r in conn.execute("SELECT id FROM tasks").fetchall()]
        task_id = _validate_id(id, "任务") if id else _auto_task_id(conn)
        if task_id in ids:
            raise AppError_("duplicate_id", f"任务编号已存在：{task_id}", 409)
        _ensure_agent_exists(conn, assignee, "assignee")
        _ensure_agent_exists(conn, reviewer, "reviewer")
        for dep in deps:
            if dep == task_id:
                raise AppError_("dependency_self", "任务不能依赖自身", 422)
            _ensure_task(conn, dep)
        _check_dependency_cycle(conn, task_id, deps)
        if sla_hours is not None and float(sla_hours) <= 0:
            raise AppError_("invalid_sla", "SLA 小时数必须大于 0", 422)

        conn.execute(
            "INSERT INTO tasks(id, milestone_id, title, description, status, priority, assignee, reviewer, depends_on, write_scope, refs, tags,"
            " base_commit, sla_hours, due_at, progress, sort_order, version, source, created_at, created_by, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                task_id, milestone_id, title, _clean_str(description), D.TODO, prio, assignee, reviewer,
                json.dumps(deps, ensure_ascii=False), json.dumps(scope, ensure_ascii=False),
                json.dumps(ref_list, ensure_ascii=False), json.dumps(tag_list, ensure_ascii=False),
                _clean_str(base_commit), float(sla_hours) if sla_hours is not None else None, due_at,
                0, int(sort_order), 1, source, ts, created_by or actor["id"], ts,
            ),
        )
        sub_titles: list[tuple[str, str]] = []
        for item in subtasks or []:
            if isinstance(item, str):
                st, sd = _clean_str(item), ""
            elif isinstance(item, dict):
                st, sd = _clean_str(item.get("title")), _clean_str(item.get("description"))
            else:
                continue
            if st:
                sub_titles.append((st, sd))
        for idx, (st, sd) in enumerate(sub_titles, start=1):
            sid = f"{task_id}.AC{idx}"
            conn.execute(
                "INSERT INTO subtasks(id, task_id, title, description, status, sort_order, created_at, updated_at) VALUES(?,?,?,?,'todo',?,?,?)",
                (sid, task_id, st, sd, idx, ts, ts),
            )
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(
            conn, type="task.created", entity_type="task", entity_id=task_id, task_id=task_id, actor=actor["id"],
            message=f"创建任务「{title}」：负责人 {assignee or '未指派'}，验收人 {reviewer or '未指派'}，验收项 {len(sub_titles)} 项",
            data={"milestone_id": milestone_id, "subtask_count": len(sub_titles), "source": source}, ts=ts,
        )
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


def update_task(db: Database, broker: EventBroker | None, actor_id: str | None, task_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    allowed = {"title", "description", "assignee", "reviewer", "priority", "depends_on", "write_scope", "refs", "tags", "base_commit", "sla_hours", "due_at", "milestone_id", "sort_order"}
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _require_owner(actor, "修改任务定义")
        task = _get_task_row(conn, task_id)
        fields: dict[str, Any] = {}
        for key, value in patch.items():
            if key not in allowed or value is None and key not in ("assignee", "reviewer", "sla_hours", "due_at"):
                continue
            if key == "title":
                if not _clean_str(value):
                    raise AppError_("invalid_title", "任务标题不能为空", 422)
                fields["title"] = _clean_str(value)
            elif key == "description":
                fields["description"] = _clean_str(value)
            elif key in ("assignee", "reviewer"):
                val = _clean_str(value) or None
                _ensure_agent_exists(conn, val, key)
                fields[key] = val
            elif key == "priority":
                fields["priority"] = _priority(value)
            elif key == "depends_on":
                deps = _clean_list(value)
                if task_id in deps:
                    raise AppError_("dependency_self", "任务不能依赖自身", 422)
                for dep in deps:
                    _ensure_task(conn, dep)
                _check_dependency_cycle(conn, task_id, deps)
                fields["depends_on"] = json.dumps(deps, ensure_ascii=False)
            elif key in ("write_scope", "refs", "tags"):
                fields[key] = json.dumps(_clean_list(value), ensure_ascii=False)
            elif key == "base_commit":
                fields["base_commit"] = _clean_str(value)
            elif key == "milestone_id":
                _ensure_milestone(conn, _clean_str(value))
                fields["milestone_id"] = _clean_str(value)
            elif key == "sla_hours":
                if value is None or value == "":
                    fields["sla_hours"] = None
                else:
                    f = float(value)
                    if f <= 0:
                        raise AppError_("invalid_sla", "SLA 小时数必须大于 0", 422)
                    fields["sla_hours"] = f
            elif key == "due_at":
                fields["due_at"] = _clean_str(value) or None
            elif key == "sort_order":
                fields["sort_order"] = int(value)

        changed = {k: v for k, v in fields.items() if task.get(k) != v}
        if not changed:
            raise AppError_("empty_update", "没有实际变化的字段", 422)
        changed["updated_at"] = ts
        changed["version"] = task["version"] + 1
        sets = ", ".join(f"{k}=?" for k in changed)
        conn.execute(f"UPDATE tasks SET {sets} WHERE id=?", (*changed.values(), task_id))
        _touch_agent(conn, actor["id"], ts)
        names = [k for k in changed if k not in ("updated_at", "version")]
        ev = _append_event(conn, type="task.updated", entity_type="task", entity_id=task_id, task_id=task_id, actor=actor["id"], message=f"更新任务字段：{', '.join(names)}", data={"fields": names}, ts=ts)
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


# ---------------------------------------------------------------------------
# 状态流转（唯一改 status 的入口）
# ---------------------------------------------------------------------------
def transition_task(
    db: Database,
    broker: EventBroker | None,
    task_id: str,
    *,
    to: str,
    actor_id: str | None,
    note: str = "",
    reason: str = "",
    ref: str | None = None,
) -> dict[str, Any]:
    try:
        to_status = D.normalize_status(to)
    except D.AppError as exc:
        raise AppError_(exc.code, exc.message, 422) from exc
    ts = now_iso()
    note = _clean_str(note)
    reason = _clean_str(reason)
    ref = _clean_str(ref) or None

    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        task = _get_task_row(conn, task_id)
        from_status = task["status"]
        from_label = D.STATUS_META.get(from_status, {}).get("label", from_status)
        to_label = D.STATUS_META.get(to_status, {}).get("label", to_status)
        if from_status in D.TERMINAL_STATUSES:
            raise AppError_("terminal_state", f"任务已处于终态「{from_label}」，不可再流转", 409)
        tr = D.find_transition(from_status, to_status)
        if not tr:
            raise AppError_("invalid_transition", f"不允许从「{from_label}」直接流转到「{to_label}」", 409, detail={"from": from_status, "to": to_status})
        actor_public = {"id": actor["id"], "role": actor["role"], "role_label": D.AGENT_ROLE_LABELS.get(actor["role"], actor["role"])}
        if not D.actor_can(actor_public, tr, task):
            raise AppError_("forbidden", f"身份 {actor['id']}（{actor_public['role_label']}）无权执行「{tr['label']}」", 403, detail={"verb": tr["verb"], "to": to_status})
        if tr.get("require_reason") and not reason:
            raise AppError_("reason_required", f"「{tr['label']}」必须填写原因（reason）", 422)
        if tr.get("require_subtasks_all_done"):
            subs = conn.execute("SELECT status FROM subtasks WHERE task_id=?", (task_id,)).fetchall()
            total = len(subs)
            done = sum(1 for s in subs if s["status"] == "done")
            if total and done < total:
                raise AppError_("subtasks_incomplete", f"还有 {total - done} 项验收项未完成（已完成 {done}/{total}），全部完成后才能提交验收", 409, detail={"done": done, "total": total})

        updates: dict[str, Any] = {"status": to_status, "updated_at": ts, "version": task["version"] + 1}
        if to_status == D.STARTED:
            updates["started_at"] = task.get("started_at") or ts
            updates["blocked_reason"] = ""
            if from_status == D.REJECTED:
                updates["reject_reason"] = ""
            updates["last_progress_at"] = ts
        elif to_status == D.BLOCKED:
            updates["blocked_reason"] = reason
        elif to_status == D.REVIEW:
            updates["submitted_at"] = ts
            updates["last_progress_at"] = ts
            updates["progress"] = 100
        elif to_status == D.ACCEPTED:
            updates["accepted_at"] = ts
        elif to_status == D.REJECTED:
            updates["reject_reason"] = reason
        elif to_status == D.DONE:
            updates["done_at"] = ts
            updates["progress"] = 100

        sets = ", ".join(f"{k}=?" for k in updates)
        conn.execute(f"UPDATE tasks SET {sets} WHERE id=?", (*updates.values(), task_id))

        default_msg = f"{from_label} → {to_label}"
        message = note or reason or default_msg
        if note and reason:
            message = f"{reason}｜{note}"
        ev = _append_event(
            conn, type="task.transitioned", entity_type="task", entity_id=task_id, task_id=task_id,
            actor=actor["id"], from_status=from_status, to_status=to_status, message=message,
            data={"verb": tr["verb"], "label": tr["label"], "from": from_status, "to": to_status, "reason": reason, "note": note, "ref": ref}, ts=ts,
        )
        _touch_agent(conn, actor["id"], ts)
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


def progress_task(
    db: Database,
    broker: EventBroker | None,
    task_id: str,
    *,
    actor_id: str | None,
    percent: int | None = None,
    message: str = "",
    source: str = "api",
) -> dict[str, Any]:
    ts = now_iso()
    message = _clean_str(message)
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        task = _get_task_row(conn, task_id)
        _require_assignee_or_owner(actor, task, "上报进度")
        if task["status"] != D.STARTED:
            raise AppError_("invalid_state", f"仅在「进行中」可上报进度，当前状态：{D.STATUS_META[task['status']]['label']}", 409)
        total = conn.execute("SELECT COUNT(*) AS n FROM subtasks WHERE task_id=?", (task_id,)).fetchone()["n"]
        if total:
            if percent is not None:
                raise AppError_("progress_managed_by_subtasks", "该任务已配置验收项，进度由验收项完成比例自动计算，请完成/重开验收项", 409)
            subs = conn.execute("SELECT status FROM subtasks WHERE task_id=?", (task_id,)).fetchall()
            done = sum(1 for s in subs if s["status"] == "done")
            progress = round(done / total * 100)
        else:
            if percent is None:
                raise AppError_("percent_required", "未配置验收项的任务上报进度时必须提供 percent（0~100）", 422)
            if not (0 <= int(percent) <= 100):
                raise AppError_("invalid_percent", "percent 须在 0~100 之间", 422)
            progress = int(percent)
        conn.execute(
            "UPDATE tasks SET progress=?, last_progress_at=?, updated_at=?, version=version+1 WHERE id=?",
            (progress, ts, ts, task_id),
        )
        msg = message or f"进度更新至 {progress}%"
        ev = _append_event(conn, type="task.progress", entity_type="task", entity_id=task_id, task_id=task_id, actor=actor["id"], to_status=task["status"], message=msg, data={"progress": progress, "percent": percent, "source": source}, ts=ts)
        _touch_agent(conn, actor["id"], ts)
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


def comment_task(db: Database, broker: EventBroker | None, task_id: str, *, actor_id: str | None, message: str) -> dict[str, Any]:
    ts = now_iso()
    message = _clean_str(message)
    if not message:
        raise AppError_("empty_comment", "评论内容不能为空", 422)
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _get_task_row(conn, task_id)
        ev = _append_event(conn, type="task.comment", entity_type="task", entity_id=task_id, task_id=task_id, actor=actor["id"], message=message, ts=ts)
        _touch_agent(conn, actor["id"], ts)
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


# ---------------------------------------------------------------------------
# 验收项（子任务）
# ---------------------------------------------------------------------------
def _next_subtask_id(conn: sqlite3.Connection, task_id: str) -> str:
    pat = re.compile(rf"^{re.escape(task_id)}\.AC(\d+)$")
    rows = conn.execute("SELECT id FROM subtasks WHERE task_id=?", (task_id,)).fetchall()
    nums = [int(m.group(1)) for r in rows if (m := pat.match(r["id"]))]
    return f"{task_id}.AC{max(nums) + 1 if nums else 1}"


def add_subtask(db: Database, broker: EventBroker | None, task_id: str, *, actor_id: str | None, title: str, description: str = "") -> dict[str, Any]:
    ts = now_iso()
    title = _clean_str(title)
    if not title:
        raise AppError_("invalid_title", "验收项标题不能为空", 422)
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        task = _get_task_row(conn, task_id)
        _require_assignee_or_owner(actor, task, "新增验收项")
        if task["status"] in (D.REVIEW, D.ACCEPTED, D.DONE, D.CANCELLED):
            raise AppError_("invalid_state", f"当前状态「{D.STATUS_META[task['status']]['label']}」下不能新增验收项", 409)
        sid = _next_subtask_id(conn, task_id)
        conn.execute(
            "INSERT INTO subtasks(id, task_id, title, description, status, sort_order, created_at, updated_at) VALUES(?,?,?,?,'todo',?,?,?)",
            (sid, task_id, title, _clean_str(description), len(conn.execute("SELECT 1 FROM subtasks WHERE task_id=?", (task_id,)).fetchall()) + 1, ts, ts),
        )
        _recompute_task_progress(conn, task_id, ts, touch_progress=task["status"] == D.STARTED)
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(conn, type="subtask.created", entity_type="subtask", entity_id=sid, task_id=task_id, actor=actor["id"], message=f"新增验收项：{title}", data={"title": title}, ts=ts)
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


def update_subtask(db: Database, broker: EventBroker | None, subtask_id: str, *, actor_id: str | None, title: str | None = None, description: str | None = None) -> dict[str, Any]:
    ts = now_iso()
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        sub = _get_subtask_row(conn, subtask_id)
        task = _get_task_row(conn, sub["task_id"])
        _require_assignee_or_owner(actor, task, "修改验收项")
        if task["status"] in (D.DONE, D.CANCELLED):
            raise AppError_("terminal_state", "任务已关闭，验收项不可修改", 409)
        fields: dict[str, Any] = {}
        if title is not None:
            if not _clean_str(title):
                raise AppError_("invalid_title", "验收项标题不能为空", 422)
            fields["title"] = _clean_str(title)
        if description is not None:
            fields["description"] = _clean_str(description)
        if not fields:
            raise AppError_("empty_update", "没有可更新的字段", 422)
        fields["updated_at"] = ts
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE subtasks SET {sets} WHERE id=?", (*fields.values(), subtask_id))
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(conn, type="subtask.updated", entity_type="subtask", entity_id=subtask_id, task_id=sub["task_id"], actor=actor["id"], message=f"更新验收项：{', '.join(k for k in fields if k != 'updated_at')}", data={"fields": [k for k in fields if k != "updated_at"]}, ts=ts)
        detail = _detail_conn(conn, sub["task_id"])
    _publish(broker, ev)
    return detail


def delete_subtask(db: Database, broker: EventBroker | None, subtask_id: str, *, actor_id: str | None) -> dict[str, Any]:
    ts = now_iso()
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        sub = _get_subtask_row(conn, subtask_id)
        task = _get_task_row(conn, sub["task_id"])
        _require_assignee_or_owner(actor, task, "删除验收项")
        if task["status"] not in (D.TODO, D.STARTED, D.BLOCKED, D.REJECTED):
            raise AppError_("invalid_state", f"当前状态「{D.STATUS_META[task['status']]['label']}」下不能删除验收项", 409)
        conn.execute("DELETE FROM subtasks WHERE id=?", (subtask_id,))
        _recompute_task_progress(conn, task["id"], ts, touch_progress=task["status"] == D.STARTED)
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(conn, type="subtask.deleted", entity_type="subtask", entity_id=subtask_id, task_id=task["id"], actor=actor["id"], message=f"删除验收项：{sub['title']}", data={"title": sub["title"]}, ts=ts)
        detail = _detail_conn(conn, task["id"])
    _publish(broker, ev)
    return detail


def set_subtask_done(
    db: Database,
    broker: EventBroker | None,
    subtask_id: str,
    *,
    actor_id: str | None,
    done: bool,
    evidence: str = "",
    note: str = "",
) -> dict[str, Any]:
    ts = now_iso()
    evidence = _clean_str(evidence)
    note = _clean_str(note)
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        sub = _get_subtask_row(conn, subtask_id)
        task = _get_task_row(conn, sub["task_id"])
        _require_assignee_or_owner(actor, task, "勾选验收项" if done else "重开验收项")
        if done:
            if task["status"] not in (D.STARTED, D.BLOCKED):
                raise AppError_("invalid_state", f"任务处于「{D.STATUS_META[task['status']]['label']}」时不能勾选验收项（请先开始任务）", 409)
            if sub["status"] == "done":
                raise AppError_("no_change", f"验收项已完成：{sub['title']}", 409)
            conn.execute("UPDATE subtasks SET status='done', evidence=?, done_at=?, done_by=?, updated_at=? WHERE id=?", (evidence, ts, actor["id"], ts, subtask_id))
            _recompute_task_progress(conn, task["id"], ts, touch_progress=True)
            ev_type = "subtask.completed"
            msg = note or f"验收项完成：{sub['title']}"
        else:
            if sub["status"] != "done":
                raise AppError_("no_change", f"验收项尚未完成：{sub['title']}", 409)
            if task["status"] not in (D.STARTED, D.BLOCKED, D.REJECTED):
                raise AppError_("invalid_state", f"任务处于「{D.STATUS_META[task['status']]['label']}」时不能重开验收项", 409)
            conn.execute("UPDATE subtasks SET status='todo', evidence='', done_at=NULL, done_by=NULL, updated_at=? WHERE id=?", (ts, subtask_id))
            _recompute_task_progress(conn, task["id"], ts, touch_progress=task["status"] == D.STARTED)
            ev_type = "subtask.reopened"
            msg = note or f"验收项重开：{sub['title']}"
        _touch_agent(conn, actor["id"], ts)
        ev = _append_event(
            conn, type=ev_type, entity_type="subtask", entity_id=subtask_id, task_id=task["id"], actor=actor["id"],
            from_status="todo" if done else "done", to_status="done" if done else "todo", message=msg,
            data={"subtask_id": subtask_id, "title": sub["title"], "evidence": evidence, "note": note}, ts=ts,
        )
        detail = _detail_conn(conn, task["id"])
    _publish(broker, ev)
    return detail


# ---------------------------------------------------------------------------
# 执行体（agents）与心跳
# ---------------------------------------------------------------------------
def register_agent(
    db: Database,
    broker: EventBroker | None,
    actor_id: str | None,
    *,
    id: str,
    name: str,
    role: str = "executor",
    kind: str = "ai",
    machine: str = "",
    scheduler: str = "",
    title: str = "",
    note: str = "",
) -> dict[str, Any]:
    ts = now_iso()
    agent_id = _validate_id(id, "执行体")
    name = _clean_str(name)
    if not name:
        raise AppError_("invalid_name", "执行体名称不能为空", 422)
    if role not in D.AGENT_ROLES:
        raise AppError_("invalid_role", f"未知角色：{role}（可选 {', '.join(D.AGENT_ROLES)}）", 422)
    with db.write() as conn:
        actor = _require_actor(conn, actor_id, allow_bootstrap=True)
        _require_owner(actor, "登记执行体")
        existed = _get_agent(conn, agent_id)
        if existed:
            conn.execute("UPDATE agents SET name=?, role=?, kind=?, machine=?, scheduler=?, title=?, note=?, updated_at=? WHERE id=?", (name, role, kind, _clean_str(machine), _clean_str(scheduler), _clean_str(title), _clean_str(note) or existed.get("note") or "", ts, agent_id))
        else:
            conn.execute(
                "INSERT INTO agents(id, name, role, kind, machine, scheduler, title, note, status, current_task_id, last_heartbeat_at, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,'idle',NULL,NULL,?,?)",
                (agent_id, name, role, kind, _clean_str(machine), _clean_str(scheduler), _clean_str(title), _clean_str(note), ts, ts),
            )
        ev = _append_event(conn, type="agent.registered", entity_type="agent", entity_id=agent_id, actor=actor["id"], message=f"{'更新' if existed else '登记'}执行体 {agent_id}（{name}，{D.AGENT_ROLE_LABELS[role]}）", data={"role": role, "name": name}, ts=ts)
        row = _get_agent(conn, agent_id)
    _publish(broker, ev)
    return _agent_public(row, _default_settings())


def _default_settings() -> Settings:
    return Settings.from_env()


def heartbeat(
    db: Database,
    broker: EventBroker | None,
    agent_id: str,
    *,
    actor_id: str | None,
    status: str | None = None,
    current_task_id: str | None = None,
    note: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    ts = now_iso()
    settings = settings or _default_settings()
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        if actor["role"] != "owner" and actor["id"] != agent_id:
            raise AppError_("forbidden", f"身份 {actor['id']} 不能代替 {agent_id} 发送心跳", 403)
        agent = _get_agent(conn, agent_id)
        if not agent:
            raise AppError_("agent_not_found", f"执行体不存在：{agent_id}", 404)
        new_status = _clean_str(status) or agent.get("status") or "idle"
        if new_status not in ("idle", "busy", "blocked", "offline"):
            raise AppError_("invalid_agent_status", "status 仅支持 idle / busy / blocked / offline", 422)
        new_task = agent.get("current_task_id")
        if current_task_id is not None:
            new_task = _clean_str(current_task_id) or None
            if new_task:
                _ensure_task(conn, new_task)
        new_note = _clean_str(note) if note is not None else (agent.get("note") or "")
        conn.execute(
            "UPDATE agents SET status=?, current_task_id=?, note=?, last_heartbeat_at=?, updated_at=? WHERE id=?",
            (new_status, new_task, new_note, ts, ts, agent_id),
        )
        changed = (new_status != agent.get("status")) or (new_task != agent.get("current_task_id")) or (new_note != (agent.get("note") or ""))
        ev = _append_event(conn, type="agent.heartbeat", entity_type="agent", entity_id=agent_id, task_id=new_task, actor=actor["id"], message=new_note or f"心跳：{new_status}", data={"reported_status": new_status, "current_task_id": new_task, "note": new_note, "changed": changed}, ts=ts)
        row = _get_agent(conn, agent_id)
    _publish(broker, ev)
    return _agent_public(row, settings)


def get_agent_work(db: Database, agent_id: str, settings: Settings) -> dict[str, Any]:
    """执行体自助取活接口：当前任务、可开工任务、等待依赖、待返工。"""
    now = datetime.now().astimezone()
    with db.read() as conn:
        agent = _get_agent(conn, agent_id)
        if not agent:
            raise AppError_("agent_not_found", f"执行体不存在：{agent_id}", 404)
        rows = [_task_row(r) for r in conn.execute("SELECT * FROM tasks ORDER BY priority, sort_order, created_at").fetchall()]
        sub_rows = conn.execute("SELECT task_id, status FROM subtasks").fetchall()
        done_map: dict[str, int] = {}
        total_map: dict[str, int] = {}
        for s in sub_rows:
            total_map[s["task_id"]] = total_map.get(s["task_id"], 0) + 1
            if s["status"] == "done":
                done_map[s["task_id"]] = done_map.get(s["task_id"], 0) + 1
        status_map = {r["id"]: r["status"] for r in rows}
        agents = _load_agents_map(conn)

        mine: list[dict[str, Any]] = []
        ready: list[dict[str, Any]] = []
        waiting: list[dict[str, Any]] = []
        for t in rows:
            if t["assignee"] != agent_id:
                continue
            subs = [{"status": "done"}] * done_map.get(t["id"], 0) + [{"status": "todo"}] * (total_map.get(t["id"], 0) - done_map.get(t["id"], 0))
            node = _task_node(t, subs, agents, children=[])
            if t["status"] in (D.DONE, D.CANCELLED):
                continue
            unresolved = [d for d in t["depends_on"] if status_map.get(d) != D.DONE]
            if t["status"] == D.TODO and unresolved:
                waiting.append({"task": {**node, "unresolved_deps": unresolved}})
            elif t["status"] == D.TODO:
                ready.append({"task": node})
            else:
                mine.append({"task": node})
        public = _agent_public(agent, settings, now)
    return {
        "agent": public,
        "current": mine,
        "ready": ready,
        "waiting": waiting,
        "hints": {
            "start": "POST /api/v1/tasks/{id}/transition {\"to\":\"started\"}",
            "progress": "POST /api/v1/tasks/{id}/progress {\"message\":\"...\"}",
            "subtask": "POST /api/v1/subtasks/{sid}/complete {\"evidence\":\"file:line\"}",
            "submit": "POST /api/v1/tasks/{id}/transition {\"to\":\"review\",\"note\":\"...\"}",
            "heartbeat": "POST /api/v1/agents/{id}/heartbeat {\"status\":\"busy\",\"current_task_id\":\"...\"}",
        },
    }
