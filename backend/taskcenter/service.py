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

from . import __version__
from . import domain as D
from . import redaction as R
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


def _category(value: Any) -> str:
    try:
        return D.normalize_category(value)
    except D.AppError as exc:
        raise AppError_(exc.code, exc.message, 422) from exc


def _category_fields(cat: str, prefix: str = "") -> dict[str, Any]:
    """类别展示字段：category / category_label / category_color / category_desc。"""
    key = cat if cat in D.CATEGORY_META else "meta"
    meta = D.CATEGORY_META[key]
    return {
        f"{prefix}category": key,
        f"{prefix}category_label": meta["label"],
        f"{prefix}category_color": meta["color"],
        f"{prefix}category_desc": meta["desc"],
    }


# ---------------------------------------------------------------------------
# 行转换
# ---------------------------------------------------------------------------
TASK_JSON_FIELDS = ("depends_on", "write_scope", "refs", "tags")

# 用量字段（P-54 / B3）：每字段独立可选，缺失/未上报保持 None（未知），不补 0
USAGE_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")


def _clean_usage(value: Any) -> dict[str, int] | None:
    """校验并清洗任务用量：None 表示未知（未上报）；对象内只保留合法的非负整数字段。"""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise AppError_("invalid_usage", "usage 必须是 JSON 对象（字段可选：" + " / ".join(USAGE_FIELDS) + "）", 422)
    out: dict[str, int] = {}
    for key, raw in value.items():
        if key not in USAGE_FIELDS:
            raise AppError_(
                "invalid_usage",
                f"usage 不支持字段 {key!r}（可选 {', '.join(USAGE_FIELDS)}）",
                422,
                detail={"field": key, "allowed": list(USAGE_FIELDS)},
            )
        if raw is None:
            continue  # 显式 null = 该字段未知，不写入（不补 0）
        if isinstance(raw, bool):
            raise AppError_("invalid_usage", f"usage.{key} 必须是非负整数（未知请省略该字段）", 422, detail={"field": key, "value": raw})
        if isinstance(raw, float) and raw.is_integer():
            raw = int(raw)
        if not isinstance(raw, int) or raw < 0:
            raise AppError_("invalid_usage", f"usage.{key} 必须是非负整数（未知请省略该字段，不要用负数或字符串）", 422, detail={"field": key, "value": raw})
        out[key] = int(raw)
    return out


def _clean_tests(value: Any) -> dict[str, Any] | None:
    """验收项完成时附带的测试证据（P-77）：{cmd, exit_code}。"""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise AppError_("invalid_tests", "tests 必须是 JSON 对象：{cmd, exit_code}", 422)
    cmd = _clean_str(value.get("cmd"))
    exit_code = value.get("exit_code")
    if exit_code is not None:
        if isinstance(exit_code, bool) or not isinstance(exit_code, int):
            if isinstance(exit_code, float) and exit_code.is_integer():
                exit_code = int(exit_code)
            else:
                raise AppError_("invalid_tests", "tests.exit_code 必须是整数（测试命令退出码）", 422)
    out: dict[str, Any] = {}
    if cmd:
        cmd, _ = R.redact_text(cmd)
        out["cmd"] = cmd
    if exit_code is not None:
        out["exit_code"] = int(exit_code)
    return out or None


def _usage_summary(rows: list[sqlite3.Row]) -> dict[str, Any]:
    """用量汇总（P-54）：已上报任务按字段独立累加；未上报任务只进 unknown，不参与求和；total_tokens 优先用上报值，否则按 input+output 推导并标 derived。"""
    reported = 0
    unknown = 0
    sums = {f: 0 for f in USAGE_FIELDS}
    counts = {f: 0 for f in USAGE_FIELDS}
    total_sum = 0
    total_reported = 0
    total_derived = 0
    for r in rows:
        if r["status"] == D.CANCELLED:
            continue
        u = _j(r["usage"], None)
        if not isinstance(u, dict):
            unknown += 1
            continue
        reported += 1
        for f in USAGE_FIELDS:
            if isinstance(u.get(f), int) and not isinstance(u.get(f), bool):
                sums[f] += u[f]
                counts[f] += 1
        if isinstance(u.get("total_tokens"), int):
            total_sum += u["total_tokens"]
            total_reported += 1
        elif isinstance(u.get("input_tokens"), int) and isinstance(u.get("output_tokens"), int):
            total_sum += u["input_tokens"] + u["output_tokens"]
            total_reported += 1
            total_derived += 1
    fields = {f: {"sum": sums[f], "reported": counts[f], "unknown": reported - counts[f]} for f in USAGE_FIELDS}
    fields["total_tokens"] = {"sum": total_sum, "reported": total_reported, "unknown": reported - total_reported, "derived": total_derived}
    return {
        "tasks_total": reported + unknown,
        "tasks_reported": reported,
        "tasks_unknown": unknown,
        "fields": fields,
    }


def _task_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    for key in TASK_JSON_FIELDS:
        d[key] = _j(d.get(key), [])
    d["usage"] = _j(d.get("usage"), None)
    if not isinstance(d["usage"], dict):
        d["usage"] = None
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
    # P-26 / B1：事件消息与结构化数据入库前统一脱敏（事件流水会经公网网关下发到浏览器）
    message, n_msg = R.redact_text(message or "")
    data_clean, n_data = R.redact_data(data or {})
    total_redactions = n_msg + n_data
    if total_redactions:
        data_clean["redactions"] = int(data_clean.get("redactions", 0) or 0) + total_redactions
    cur = conn.execute(
        "INSERT INTO events(ts, type, entity_type, entity_id, task_id, actor, from_status, to_status, message, data)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (ts, type, entity_type, entity_id, task_id, actor, from_status, to_status, message, json.dumps(data_clean, ensure_ascii=False)),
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
        "tests": _j(d.get("tests") or None, None),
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
        **_category_fields(row.get("category") or D.META_CATEGORY),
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
        "usage": row.get("usage") if isinstance(row.get("usage"), dict) else None,
        "reap_count": int(row.get("reap_count") or 0),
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


def _prune_tree(
    tree: dict[str, Any],
    status: str | None,
    assignee: str | None,
    q: str | None,
    category: str | None = None,
) -> dict[str, Any]:
    """按筛选条件裁剪：任务命中才保留，容器无子项则裁掉。"""
    ql = (q or "").strip().lower()

    def match_task(t: dict[str, Any]) -> bool:
        if status and status != "all" and t["status"] != status:
            return False
        if assignee and assignee != "all" and t["assignee"] != assignee:
            return False
        if category and category != "all" and t.get("category") != category:
            return False
        if ql:
            hay = " ".join(
                [t["id"], t["title"], t.get("description") or "", t.get("assignee") or "", t.get("assignee_name") or "", t.get("category_label") or "", " ".join(t.get("tags") or [])]
            ).lower()
            if ql not in hay:
                return False
        return True

    if not (status not in (None, "all") or assignee not in (None, "all") or category not in (None, "all") or ql):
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
        "version": __version__,
        "node_types": [{"value": t, "label": D.NODE_TYPE_LABELS[t]} for t in D.NODE_TYPES],
        "statuses": [{"value": s, **D.STATUS_META[s]} for s in D.STATUS_ORDER],
        "categories": [{"value": c, **D.CATEGORY_META[c]} for c in D.CATEGORY_ORDER],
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
    category: str | None = None,
) -> dict[str, Any]:
    with db.read() as conn:
        tree = _build_tree_conn(conn)
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()["m"]
    if mainline_id and mainline_id != "all":
        tree["mainlines"] = [m for m in tree["mainlines"] if m["id"] == mainline_id]
    tree = _prune_tree(tree, status, assignee, q, category)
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
    category: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    tree = get_tree(db, status=status, assignee=assignee, mainline_id=mainline_id, q=q, category=category)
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


def replay_events(db: Database, after_seq: int, limit: int = 500) -> dict[str, Any]:
    """SSE 断线续传（P-68 Last-Event-ID）：按 seq 有界回放，返回紧凑事件体与是否被截断。"""
    cap = max(1, min(int(limit), 2000))
    with db.read() as conn:
        latest = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()["m"]
        rows = conn.execute("SELECT * FROM events WHERE seq>? ORDER BY seq ASC LIMIT ?", (after_seq, cap + 1)).fetchall()
    truncated = len(rows) > cap
    rows = rows[:cap]
    return {
        "seq": latest,
        "events": [_event_to_payload(_event_dict(r)) for r in rows],
        "truncated": truncated,
        "limit": cap,
    }


def list_agents(db: Database, settings: Settings) -> list[dict[str, Any]]:
    now = datetime.now().astimezone()
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM agents ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'reviewer' THEN 1 ELSE 2 END, id").fetchall()
        return [_agent_public(r, settings, now) for r in rows]


def _risks(conn: sqlite3.Connection, settings: Settings, now: datetime) -> list[dict[str, Any]]:
    """风险清单：阻塞 / 无进展（progress stale）/ 待验收老化 / 负责人离线占卡（stale_agent）/ 超期（overdue）。

    P-04 / A7：负责人离线占卡与超期只在这里披露，不自动回收；回收需 owner 显式 reap（带 reason）。
    """
    risks: list[dict[str, Any]] = []
    rows = conn.execute("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') ORDER BY updated_at").fetchall()
    agents = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM agents").fetchall()}
    ttl = settings.heartbeat_ttl
    for r in rows:
        t = _task_row(r)
        base = {"task_id": t["id"], "title": t["title"], "assignee": t.get("assignee"), "status": t["status"]}
        status_label = D.STATUS_META.get(t["status"], {}).get("label", t["status"])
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
        # 负责人离线占卡（A7）：任务处于占卡状态（进行中 / 阻塞）且负责人心跳超时或未登记
        if t["status"] in (D.STARTED, D.BLOCKED) and t.get("assignee"):
            ag = agents.get(t["assignee"])
            hb = parse_dt(ag.get("last_heartbeat_at")) if ag else None
            online = bool(hb and (now - hb).total_seconds() <= ttl)
            if not online:
                age = round((now - hb).total_seconds() / 3600, 1) if hb else None
                if not ag:
                    msg = f"负责人 {t['assignee']} 未登记，任务仍处于「{status_label}」占卡"
                elif hb is None:
                    msg = f"负责人 {t['assignee']} 从未上报心跳，任务仍处于「{status_label}」占卡"
                else:
                    msg = f"负责人 {t['assignee']} 已离线（最近心跳 {hb.strftime('%m-%d %H:%M')}），任务仍处于「{status_label}」占卡"
                risks.append({**base, "code": "stale_agent", "level": "danger", "since": _iso_or_none(hb), "age_hours": age, "message": msg, "reapable": True, "last_heartbeat_at": ag.get("last_heartbeat_at") if ag else None})
        # 超期（A7）：due_at 到期，或 started_at + sla_hours 到期（未设 due_at 时用 SLA）
        due = parse_dt(t.get("due_at"))
        due_source = "due_at"
        if due is None and t.get("sla_hours") and t.get("started_at"):
            started = parse_dt(t.get("started_at"))
            if started is not None:
                due = started + timedelta(hours=float(t["sla_hours"]))
                due_source = "sla"
        if due is not None and now > due:
            age = round((now - due).total_seconds() / 3600, 1)
            risks.append({
                **base,
                "code": "overdue",
                "level": "danger",
                "since": _iso_or_none(due),
                "age_hours": age,
                "due_at": _iso_or_none(due),
                "due_source": due_source,
                "message": f"任务已超期 {age:g} 小时（截止 {due.strftime('%Y-%m-%d %H:%M')}，来源 {due_source}）",
            })
    order = {"danger": 0, "warning": 1}
    risks.sort(key=lambda x: (order.get(x["level"], 9), -(x.get("age_hours") or 0)))
    return risks


def summary(db: Database, settings: Settings) -> dict[str, Any]:
    now = datetime.now().astimezone()
    with db.read() as conn:
        counts = {s: 0 for s in D.STATUS_ORDER}
        rows = conn.execute("SELECT status, progress, assignee, category, usage FROM tasks").fetchall()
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

    # 三类任务：每类的全量状态分布（概览页状态分布图的数据源）
    by_category: dict[str, dict[str, Any]] = {}
    for c in D.CATEGORY_ORDER:
        meta = D.CATEGORY_META[c]
        by_category[c] = {
            "category": c,
            "label": meta["label"],
            "color": meta["color"],
            "total": 0,
            "by_status": {s: 0 for s in D.STATUS_ORDER},
        }
    for r in rows:
        key = r["category"] if r["category"] in by_category else D.META_CATEGORY
        item = by_category[key]
        item["total"] += 1
        item["by_status"][r["status"]] = item["by_status"].get(r["status"], 0) + 1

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
        "by_category": [by_category[c] for c in D.CATEGORY_ORDER],
        "usage": _usage_summary(rows),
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


# ---------------------------------------------------------------------------
# 写范围门与「下一任务」确定性选择（P-37）
# ---------------------------------------------------------------------------
_PRIO_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def _scope_root(value: Any) -> str:
    """写范围归一化：小写、正斜杠、去 ``./`` 前缀与 ``/**`` ``/*`` 后缀。"""
    s = str(value or "").strip().replace("\\", "/").lower()
    while s.startswith("./"):
        s = s[2:]
    for suffix in ("/**", "/*"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s.rstrip("/")


def _scope_overlap(a: str, b: str) -> bool:
    """按路径段判断重叠：相等，或一方是另一方的前缀目录。"""
    if not a or not b:
        return False
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _scope_conflicts(
    conn: sqlite3.Connection,
    *,
    milestone_id: str,
    scope: list[str],
    exclude_task_id: str | None = None,
    statuses: tuple[str, ...] = (D.TODO, D.STARTED),
) -> list[dict[str, Any]]:
    roots = [(str(s), _scope_root(s)) for s in scope if _scope_root(s)]
    if not roots:
        return []
    marks = ",".join("?" for _ in statuses)
    rows = conn.execute(
        f"SELECT id, title, status, write_scope FROM tasks WHERE milestone_id=? AND status IN ({marks}) ORDER BY id",
        (milestone_id, *statuses),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        if exclude_task_id and r["id"] == exclude_task_id:
            continue
        theirs = _clean_list(_j(r["write_scope"], []))
        hits: list[dict[str, str]] = []
        for raw, root in roots:
            for other in theirs:
                oroot = _scope_root(other)
                if _scope_overlap(root, oroot):
                    hits.append({"ours": raw, "theirs": other})
        if hits:
            sm = D.STATUS_META.get(r["status"], {})
            out.append({"task_id": r["id"], "title": r["title"], "status": r["status"], "status_label": sm.get("label", r["status"]), "overlaps": hits[:6]})
    return out


def _require_no_scope_conflict(
    conn: sqlite3.Connection,
    milestone_id: str,
    scope: list[str],
    *,
    exclude_task_id: str | None = None,
) -> None:
    conflicts = _scope_conflicts(conn, milestone_id=milestone_id, scope=scope, exclude_task_id=exclude_task_id)
    if conflicts:
        ids = "、".join(c["task_id"] for c in conflicts[:3])
        raise AppError_(
            "scope_conflict",
            f"写范围与同里程碑内未完成任务冲突（{ids}）：拆分写范围或等待对方完成后再创建/修改",
            409,
            detail={"milestone_id": milestone_id, "conflicts": conflicts},
        )


def _pick_next(
    conn: sqlite3.Connection,
    rows: list[dict[str, Any]],
    *,
    agent_id: str | None = None,
    done_map: dict[str, int] | None = None,
    total_map: dict[str, int] | None = None,
    agents: dict[str, str] | None = None,
) -> dict[str, Any]:
    """确定性「下一任务」：仅候选 = 待开始 + 依赖全部完成（+ 指定负责人）；
    排序 = 优先级（P0→P3）→ 依赖数（少优先）→ 任务编号。不靠模型临场决定。"""
    agents = agents if agents is not None else _load_agents_map(conn)
    if done_map is None or total_map is None:
        done_map, total_map = {}, {}
        for s in conn.execute("SELECT task_id, status FROM subtasks").fetchall():
            total_map[s["task_id"]] = total_map.get(s["task_id"], 0) + 1
            if s["status"] == "done":
                done_map[s["task_id"]] = done_map.get(s["task_id"], 0) + 1
    status_map = {r["id"]: r["status"] for r in rows}
    cands: list[dict[str, Any]] = []
    for t in rows:
        if t["status"] != D.TODO:
            continue
        if agent_id is not None and t.get("assignee") != agent_id:
            continue
        unresolved = [d for d in t["depends_on"] if status_map.get(d) != D.DONE]
        if unresolved:
            continue
        done = done_map.get(t["id"], 0)
        total = total_map.get(t["id"], 0)
        subs = [{"status": "done"}] * done + [{"status": "todo"}] * (total - done)
        node = _task_node(t, subs, agents, children=[])
        # 并行资格（[P]）：写范围非空 + 无未完成依赖（候选已满足）+ 不与在制（started）任务写范围重叠
        conflicts = _scope_conflicts(conn, milestone_id=t["milestone_id"], scope=t["write_scope"], exclude_task_id=t["id"], statuses=(D.STARTED,))
        cands.append({**node, "depends_on_count": len(t["depends_on"]), "parallel": bool(t["write_scope"]) and not conflicts, "scope_conflicts": conflicts})
    cands.sort(key=lambda n: (_PRIO_RANK.get(n.get("priority") or "", 9), n["depends_on_count"], n["id"]))
    return {
        "rule": "优先级（P0→P3）→ 依赖数（少优先）→ 任务编号",
        "candidates": cands,
        "next": cands[0] if cands else None,
    }


def get_next_task(db: Database, *, agent_id: str | None = None) -> dict[str, Any]:
    """GET /api/v1/next：给出确定性排序的下一任务与候选清单。"""
    agent_id = _clean_str(agent_id) or None
    with db.read() as conn:
        agent_public = None
        if agent_id:
            agent = _get_agent(conn, agent_id)
            if not agent:
                raise AppError_("agent_not_found", f"执行体不存在：{agent_id}", 404)
            agent_public = {"id": agent["id"], "name": agent["name"], "role": agent["role"], "role_label": D.AGENT_ROLE_LABELS.get(agent["role"], agent["role"])}
        rows = [_task_row(r) for r in conn.execute("SELECT * FROM tasks ORDER BY id").fetchall()]
        picked = _pick_next(conn, rows, agent_id=agent_id)
    return {"generated_at": now_iso(), "agent": agent_public, **picked}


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
    category: Any = D.META_CATEGORY,
    depends_on: Any = None,
    write_scope: Any = None,
    refs: Any = None,
    tags: Any = None,
    base_commit: str = "",
    sla_hours: float | None = None,
    due_at: str | None = None,
    usage: Any = None,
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
    cat = _category(category)
    deps = _clean_list(depends_on)
    scope = _clean_list(write_scope)
    ref_list = _clean_list(refs)
    tag_list = _clean_list(tags)
    assignee = _clean_str(assignee) or None
    reviewer = _clean_str(reviewer) or None
    usage_clean = _clean_usage(usage)
    desc_clean, _ = R.redact_text(_clean_str(description))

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
        if scope and source != "import":
            _require_no_scope_conflict(conn, milestone_id, scope)
        if sla_hours is not None and float(sla_hours) <= 0:
            raise AppError_("invalid_sla", "SLA 小时数必须大于 0", 422)

        conn.execute(
            "INSERT INTO tasks(id, milestone_id, title, description, status, category, priority, assignee, reviewer, depends_on, write_scope, refs, tags,"
            " base_commit, sla_hours, due_at, usage, progress, sort_order, version, source, created_at, created_by, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                task_id, milestone_id, title, desc_clean, D.TODO, cat, prio, assignee, reviewer,
                json.dumps(deps, ensure_ascii=False), json.dumps(scope, ensure_ascii=False),
                json.dumps(ref_list, ensure_ascii=False), json.dumps(tag_list, ensure_ascii=False),
                _clean_str(base_commit), float(sla_hours) if sla_hours is not None else None, due_at,
                None if usage_clean is None else json.dumps(usage_clean, ensure_ascii=False),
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
            message=f"创建任务「{title}」：{D.CATEGORY_META[cat]['label']}，负责人 {assignee or '未指派'}，验收人 {reviewer or '未指派'}，验收项 {len(sub_titles)} 项",
            data={"milestone_id": milestone_id, "category": cat, "subtask_count": len(sub_titles), "source": source}, ts=ts,
        )
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


def update_task(db: Database, broker: EventBroker | None, actor_id: str | None, task_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    allowed = {"title", "description", "assignee", "reviewer", "priority", "category", "depends_on", "write_scope", "refs", "tags", "base_commit", "sla_hours", "due_at", "usage", "milestone_id", "sort_order"}
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _require_owner(actor, "修改任务定义")
        task = _get_task_row(conn, task_id)
        fields: dict[str, Any] = {}
        for key, value in patch.items():
            if key not in allowed or value is None and key not in ("assignee", "reviewer", "sla_hours", "due_at", "usage"):
                continue
            if key == "title":
                if not _clean_str(value):
                    raise AppError_("invalid_title", "任务标题不能为空", 422)
                fields["title"] = _clean_str(value)
            elif key == "description":
                desc_clean, _ = R.redact_text(_clean_str(value))
                fields["description"] = desc_clean
            elif key == "usage":
                fields["usage"] = None if value is None else json.dumps(_clean_usage(value), ensure_ascii=False)
            elif key in ("assignee", "reviewer"):
                val = _clean_str(value) or None
                _ensure_agent_exists(conn, val, key)
                fields[key] = val
            elif key == "priority":
                fields["priority"] = _priority(value)
            elif key == "category":
                fields["category"] = _category(value)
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

        if task["status"] not in D.TERMINAL_STATUSES and ("write_scope" in fields or "milestone_id" in fields):
            new_scope = _clean_list(json.loads(fields["write_scope"])) if "write_scope" in fields else task["write_scope"]
            new_ms = fields.get("milestone_id", task["milestone_id"])
            if new_scope:
                _require_no_scope_conflict(conn, new_ms, new_scope, exclude_task_id=task_id)
        changed: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "usage":
                if _j(v, None) != task.get("usage"):
                    changed[k] = v
            elif task.get(k) != v:
                changed[k] = v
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
    expected_version: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    try:
        to_status = D.normalize_status(to)
    except D.AppError as exc:
        raise AppError_(exc.code, exc.message, 422) from exc
    ts = now_iso()
    note = _clean_str(note)
    reason = _clean_str(reason)
    ref = _clean_str(ref) or None
    idem_key = _clean_str(idempotency_key) or None

    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        # A4 / P-15：幂等键——同一 key 的重复流转直接返回当前结果，不重复写事件、不再推进版本号
        if idem_key:
            prev = conn.execute("SELECT * FROM idempotency_keys WHERE key=?", (idem_key,)).fetchone()
            if prev is not None:
                if prev["action"] == "transition" and prev["task_id"] == task_id and prev["actor"] == actor["id"] and prev["to_status"] == to_status:
                    detail = _detail_conn(conn, task_id)
                    detail["idempotent_replay"] = True
                    detail["idempotency_key"] = idem_key
                    return detail
                raise AppError_(
                    "idempotency_conflict",
                    f"幂等键 {idem_key} 已用于其他请求（{prev['action']} {prev['task_id']} → {prev['to_status'] or '-'}）",
                    409,
                    detail={"key": idem_key, "task_id": prev["task_id"], "action": prev["action"], "to": prev["to_status"]},
                )
        task = _get_task_row(conn, task_id)
        # A4 / P-15：乐观锁——请求带的 expected_version 与当前版本不一致即拒绝（重试/并发写入保护）
        if expected_version is not None and int(expected_version) != int(task["version"]):
            raise AppError_(
                "version_conflict",
                f"任务版本已变化（期望 v{int(expected_version)}，当前 v{task['version']}），请刷新后重试",
                409,
                detail={"task_id": task_id, "expected": int(expected_version), "actual": int(task["version"])},
            )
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
        # A3 / P-77：证据门——提交验收前每项已完成的验收项都必须有证据（evidence）
        if tr.get("verb") == "submit":
            rows = conn.execute("SELECT id, title, evidence FROM subtasks WHERE task_id=? AND status='done' ORDER BY sort_order, id", (task_id,)).fetchall()
            missing = [{"id": r["id"], "title": r["title"]} for r in rows if not (r["evidence"] or "").strip()]
            if missing:
                raise AppError_(
                    "evidence_missing",
                    f"还有 {len(missing)} 项验收项缺少证据（evidence），补齐后才能提交验收",
                    409,
                    detail={"missing": missing, "done": len(rows)},
                )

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
        if idem_key:
            conn.execute(
                "INSERT INTO idempotency_keys(key, action, task_id, actor, to_status, seq, created_at) VALUES(?,?,?,?,?,?,?)",
                (idem_key, "transition", task_id, actor["id"], to_status, ev["seq"], ts),
            )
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
    usage: Any = None,
    source: str = "api",
) -> dict[str, Any]:
    ts = now_iso()
    message = _clean_str(message)
    usage_clean = _clean_usage(usage)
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
        if usage_clean is not None:
            conn.execute(
                "UPDATE tasks SET progress=?, last_progress_at=?, updated_at=?, version=version+1, usage=? WHERE id=?",
                (progress, ts, ts, json.dumps(usage_clean, ensure_ascii=False), task_id),
            )
        else:
            conn.execute(
                "UPDATE tasks SET progress=?, last_progress_at=?, updated_at=?, version=version+1 WHERE id=?",
                (progress, ts, ts, task_id),
            )
        msg = message or f"进度更新至 {progress}%"
        data: dict[str, Any] = {"progress": progress, "percent": percent, "source": source}
        if usage_clean is not None:
            data["usage"] = usage_clean
        ev = _append_event(conn, type="task.progress", entity_type="task", entity_id=task_id, task_id=task_id, actor=actor["id"], to_status=task["status"], message=msg, data=data, ts=ts)
        _touch_agent(conn, actor["id"], ts)
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


def comment_task(db: Database, broker: EventBroker | None, task_id: str, *, actor_id: str | None, message: str, kind: str = "comment") -> dict[str, Any]:
    ts = now_iso()
    message = _clean_str(message)
    if not message:
        raise AppError_("empty_comment", "评论内容不能为空", 422)
    kind_clean = _clean_str(kind).lower() or "comment"
    if kind_clean not in ("comment", "ruling"):
        raise AppError_("invalid_kind", "评论类型仅支持 comment（普通评论）或 ruling（裁定 / Ruling）", 422)
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _get_task_row(conn, task_id)
        ev_type = "task.ruling" if kind_clean == "ruling" else "task.comment"
        data = {"kind": kind_clean} if kind_clean == "ruling" else None
        ev = _append_event(conn, type=ev_type, entity_type="task", entity_id=task_id, task_id=task_id, actor=actor["id"], message=message, data=data, ts=ts)
        _touch_agent(conn, actor["id"], ts)
        detail = _detail_conn(conn, task_id)
    _publish(broker, ev)
    return detail


def handoff_task(
    db: Database,
    broker: EventBroker | None,
    task_id: str,
    *,
    actor_id: str | None,
    to: str,
    reason: str,
    note: str = "",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """控制权转移（P-60 / A5）：显式 task.handed_off 事件，记录 from→to / 原因 / 目标可达性；目标离线只告警不阻止。"""
    ts = now_iso()
    to_id = _clean_str(to)
    reason = _clean_str(reason)
    note = _clean_str(note)
    settings = settings or _default_settings()
    if not to_id:
        raise AppError_("invalid_target", "必须指定接手执行体（to）", 422)
    if not reason:
        raise AppError_("reason_required", "控制权转移必须填写原因（reason）", 422)
    now = datetime.now().astimezone()
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        task = _get_task_row(conn, task_id)
        from_status = task["status"]
        if from_status in D.TERMINAL_STATUSES:
            raise AppError_("terminal_state", f"任务已处于终态「{D.STATUS_META[from_status]['label']}」，不可转交", 409)
        target = _get_agent(conn, to_id)
        if not target:
            raise AppError_("agent_not_found", f"接手执行体不存在：{to_id}", 404)
        cur = task.get("assignee")
        if actor.get("role") != "owner" and cur != actor["id"]:
            raise AppError_("forbidden", f"仅当前负责人或主控可转交（当前负责人：{cur or '未指派'}）", 403)
        if not cur:
            raise AppError_("not_assigned", "任务尚未指派负责人，无法转交（请先指派）", 409)
        if cur == to_id:
            raise AppError_("no_change", f"{to_id} 已经是该任务的负责人", 409)
        target_pub = _agent_public(target, settings, now)
        target_online = bool(target_pub.get("online"))
        warnings = [] if target_online else ["target_offline"]
        conn.execute(
            "UPDATE tasks SET assignee=?, updated_at=?, version=version+1 WHERE id=?",
            (to_id, ts, task_id),
        )
        note_text = f"控制权转移：{cur} → {to_id}（{reason}）" + (f"；{note}" if note else "")
        ev = _append_event(
            conn, type="task.handed_off", entity_type="task", entity_id=task_id, task_id=task_id, actor=actor["id"],
            from_status=from_status, to_status=from_status, message=note_text,
            data={
                "from": cur, "to": to_id, "reason": reason, "note": note, "by": actor["id"],
                "target_online": target_online, "target_role": target.get("role") or "",
                "target_last_heartbeat_at": target.get("last_heartbeat_at"),
            },
            ts=ts,
        )
        _touch_agent(conn, actor["id"], ts)
        detail = _detail_conn(conn, task_id)
        detail["warnings"] = warnings
        detail["handoff"] = {"from": cur, "to": to_id, "reason": reason, "target_online": target_online}
    _publish(broker, ev)
    return detail


def reap_task(
    db: Database,
    broker: EventBroker | None,
    task_id: str,
    *,
    actor_id: str | None,
    reason: str = "",
    force: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """显式回收（P-04 / A7）：只由 owner 触发，释放负责人占卡（任务回到 todo、负责人清空），幂等且留痕。

    - 负责人离线（心跳超过 TTL / 未登记 / 从未心跳）时允许回收；负责人仍在线需显式 force=true；
    - 已回收过（todo + 无负责人 + reap_count>0）再次调用返回 already=true，不重复写事件；
    - 不自动回收：风险清单只披露 stale_agent，回收必须走这里。
    """
    ts = now_iso()
    reason = _clean_str(reason)
    settings = settings or _default_settings()
    now = datetime.now().astimezone()
    with db.write() as conn:
        actor = _require_actor(conn, actor_id)
        _require_owner(actor, "回收任务（reap）")
        task = _get_task_row(conn, task_id)
        # 幂等：已回收过，直接返回当前结果（不重复写事件）
        if task["status"] == D.TODO and not task.get("assignee") and int(task.get("reap_count") or 0) > 0:
            detail = _detail_conn(conn, task_id)
            detail["reaped"] = False
            detail["already"] = True
            return detail
        if task["status"] not in (D.STARTED, D.BLOCKED):
            raise AppError_(
                "not_reapable",
                f"仅「进行中」或「阻塞」且占卡的任务可回收（当前：{D.STATUS_META.get(task['status'], {}).get('label', task['status'])}）",
                409,
                detail={"status": task["status"]},
            )
        assignee = task.get("assignee")
        if not assignee:
            raise AppError_("not_reapable", "任务没有负责人，无需回收", 409, detail={"status": task["status"], "assignee": None})
        agent = _get_agent(conn, assignee)
        online = bool(agent and _agent_public(agent, settings, now).get("online"))
        if online and not force:
            raise AppError_(
                "assignee_online",
                f"负责人 {assignee} 仍在线（最近心跳 {agent.get('last_heartbeat_at')}），确需回收请带 force=true",
                409,
                detail={"assignee": assignee, "last_heartbeat_at": agent.get("last_heartbeat_at")},
            )
        new_reap_count = int(task.get("reap_count") or 0) + 1
        conn.execute(
            "UPDATE tasks SET status=?, assignee=NULL, started_at=NULL, last_progress_at=NULL, blocked_reason='', reject_reason='',"
            " reap_count=?, updated_at=?, version=version+1 WHERE id=?",
            (D.TODO, new_reap_count, ts, task_id),
        )
        msg = f"显式回收任务：释放 {assignee} 的占卡（原状态 {D.STATUS_META[task['status']]['label']}，第 {new_reap_count} 次回收）" + (f"；原因：{reason}" if reason else "")
        ev = _append_event(
            conn, type="task.reaped", entity_type="task", entity_id=task_id, task_id=task_id, actor=actor["id"],
            from_status=task["status"], to_status=D.TODO, message=msg,
            data={
                "from_status": task["status"], "from_assignee": assignee, "reason": reason,
                "force": bool(force), "assignee_online": online, "reap_count": new_reap_count,
            },
            ts=ts,
        )
        _touch_agent(conn, actor["id"], ts)
        detail = _detail_conn(conn, task_id)
        detail["reaped"] = True
        detail["already"] = False
        detail["reap_count"] = new_reap_count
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
    tests: Any = None,
) -> dict[str, Any]:
    ts = now_iso()
    evidence = _clean_str(evidence)
    evidence, _ = R.redact_text(evidence)
    note = _clean_str(note)
    tests_clean = _clean_tests(tests)
    if tests_clean and tests_clean.get("exit_code") not in (None, 0):
        # P-77：失败不记账——测试命令退出码非 0 时验收项不能记为完成
        raise AppError_("tests_failed", f"测试命令退出码为 {tests_clean.get('exit_code')}（非 0），测试未通过，不能将验收项记为完成", 409, detail={"tests": tests_clean})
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
            conn.execute(
                "UPDATE subtasks SET status='done', evidence=?, tests=?, done_at=?, done_by=?, updated_at=? WHERE id=?",
                (evidence, json.dumps(tests_clean, ensure_ascii=False) if tests_clean else "", ts, actor["id"], ts, subtask_id),
            )
            _recompute_task_progress(conn, task["id"], ts, touch_progress=True)
            ev_type = "subtask.completed"
            msg = note or f"验收项完成：{sub['title']}"
        else:
            if sub["status"] != "done":
                raise AppError_("no_change", f"验收项尚未完成：{sub['title']}", 409)
            if task["status"] not in (D.STARTED, D.BLOCKED, D.REJECTED):
                raise AppError_("invalid_state", f"任务处于「{D.STATUS_META[task['status']]['label']}」时不能重开验收项", 409)
            conn.execute("UPDATE subtasks SET status='todo', evidence='', tests='', done_at=NULL, done_by=NULL, updated_at=? WHERE id=?", (ts, subtask_id))
            _recompute_task_progress(conn, task["id"], ts, touch_progress=task["status"] == D.STARTED)
            ev_type = "subtask.reopened"
            msg = note or f"验收项重开：{sub['title']}"
        _touch_agent(conn, actor["id"], ts)
        ev_data: dict[str, Any] = {"subtask_id": subtask_id, "title": sub["title"], "evidence": evidence, "note": note}
        if done and tests_clean:
            ev_data["tests"] = tests_clean
        ev = _append_event(
            conn, type=ev_type, entity_type="subtask", entity_id=subtask_id, task_id=task["id"], actor=actor["id"],
            from_status="todo" if done else "done", to_status="done" if done else "todo", message=msg,
            data=ev_data, ts=ts,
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
        picked = _pick_next(conn, rows, agent_id=agent_id, done_map=done_map, total_map=total_map, agents=agents)
    return {
        "agent": public,
        "current": mine,
        "ready": ready,
        "waiting": waiting,
        "next": picked["next"],
        "next_rule": picked["rule"],
        "hints": {
            "next": "GET /api/v1/next?agent=<id>",
            "start": "POST /api/v1/tasks/{id}/transition {\"to\":\"started\"}",
            "progress": "POST /api/v1/tasks/{id}/progress {\"message\":\"...\"}",
            "subtask": "POST /api/v1/subtasks/{sid}/complete {\"evidence\":\"file:line\"}",
            "submit": "POST /api/v1/tasks/{id}/transition {\"to\":\"review\",\"note\":\"...\"}",
            "heartbeat": "POST /api/v1/agents/{id}/heartbeat {\"status\":\"busy\",\"current_task_id\":\"...\"}",
        },
    }
