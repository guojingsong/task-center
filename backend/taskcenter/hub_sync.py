"""V2 任务中枢数据对齐（hub sync，schema v2）：任务中心 ↔ V2 任务中枢双向增量同步。

背景：任务中心（本服务）与 V2 任务中枢（hub_gateway /api/v1/*，W3 的 tasks.db，schema v2）此前并行，
两套任务数据不一致。本模块按「中枢为 V2 执行线权威、任务中心做增强视图」的口径做双向对齐：

  * 枢纽 → 任务中心（拉取 GET /api/v1/export，X-Hub-Token 或 Basic）：
      - 中枢有而本地无的任务：在本地新建（source=v2-sync，按编号归类到里程碑）；
      - 两侧都有且中枢 updated_at 更新（或本地推送被拒后以中枢为准）：把有差异的字段回填本地并记 task.synced 事件；
      - 中枢事件（task_events）：按 hub_event_id 幂等去重后写入本地时间线（task.created / task.transitioned /
        task.progress / 其余为 task.comment）；旧导入基线（meta.v2_import_at 之前的历史事件）只登记不重复导入；
      - 中枢验收记录（acceptances）：按 acceptance id 幂等去重，写成 task.acceptance 事件（验收结论权威在中枢）。
  * 任务中心 → 中枢（POST / PATCH /api/v1/tasks，key=任务编号，X-Actor=hub_sync_actor）：
      - 本地有而中枢无的任务：在中枢建档（batch=taskcenter，meta.taskcenter 标来源）；T-001/T-002 等改进点任务由此进入中枢；
      - 两侧都有且本地 updated_at 更新：只把有差异的字段 PATCH 给中枢，带上次见过的 hub version 做乐观锁；
      - 中枢状态机拒绝（如 accepted→started 重开）或 version_conflict：以中枢为准回拉并记 warning。
  * 防回声：本次推送之后中枢新产生的事件（id > 拉取时最大事件 id，且属于本次推送的任务）只登记 seen、不回灌本地时间线。
  * 字段映射（wire）：title ↔ title、spec ↔ description、status ↔ status、owner ↔ assignee、reviewer ↔ reviewer、
    priority（中枢 1..5 ↔ 本地 P0..P3，映射见下，P0 在中枢侧记为 1 属有损）、due ↔ due_at、tags（逗号串 ↔ 列表）、
    write_scope ↔ write_scope、depends_on ↔ depends_on、base_commit ↔ base_commit。
  * 幂等/状态表（schema v4）：hub_links（每任务的上次对齐版本与中枢版本）、hub_seen_events、hub_seen_acceptances；
    上次同步摘要存 meta['hub_sync_last']。

触发：应用启动后按 settings.hub_sync_interval 周期执行（>0 时），写操作成功后 1.5s 防抖触发一次，
另有 POST /api/v1/hub/sync 手动触发与 taskctl sync-hub。
"""
from __future__ import annotations

import base64
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from . import __version__
from . import domain as D
from . import redaction as R
from . import service as S
from .broker import EventBroker
from .config import Settings
from .db import Database

BATCH_DEFAULT = "taskcenter"
SYNC_ACTOR_DEFAULT = "W1"

# 中枢 priority 1..5（1 最高）↔ 任务中心 P0..P3；P0 在枢纽没有独立档，映射为 1（有损，文档已注明）
HUB_PRIORITY_TO_TC = {0: "P0", 1: "P1", 2: "P2", 3: "P3", 4: "P3", 5: "P3"}
TC_PRIORITY_TO_HUB = {"P0": 1, "P1": 1, "P2": 2, "P3": 3}
HUB_KIND_EVENT = {"created": "task.created", "status_change": "task.transitioned", "progress": "task.progress"}
TERMINAL = D.TERMINAL_STATUSES

_SYNC_LOCK = threading.Lock()
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 不走环境代理（本机/回环同步）


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _trim(text: Any, limit: int) -> str:
    return str(text or "")[:limit]


def _int(value: Any, default: int = 0) -> int:
    try:
        if isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [x.strip() for x in value.split(",")]
    elif isinstance(value, (list, tuple)):
        parts = [str(x).strip() for x in value]
    else:
        return []
    out: list[str] = []
    for item in parts:
        if item and item not in out:
            out.append(item)
    return out


def _split_tags(value: Any) -> list[str]:
    return _str_list(value)


def _parse_ranges(text: Any) -> list[tuple[int, int]]:
    """回声事件窗口列表：[[from, to], ...]（from 不含、to 含）。"""
    if not text:
        return []
    try:
        raw = json.loads(text) if isinstance(text, str) else text
    except (TypeError, ValueError):
        return []
    out: list[tuple[int, int]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                try:
                    f, t = int(item[0]), int(item[1])
                except (TypeError, ValueError):
                    continue
                if t > f >= 0:
                    out.append((f, t))
    return out


def _merge_ranges(items: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for f, t in sorted(items):
        if out and f <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], t))
        else:
            out.append((f, t))
    return out


def _in_ranges(ranges: list[tuple[int, int]], hid: int) -> bool:
    return any(f < hid <= t for f, t in ranges)


def _range_all_seen(conn: Any, f: int, t: int) -> bool:
    if t - f > 200:
        return False
    for hid in range(f + 1, t + 1):
        if not conn.execute("SELECT 1 FROM hub_seen_events WHERE hub_event_id=?", (hid,)).fetchone():
            return False
    return True


def _echo_watermark(settings: Settings, key: str) -> int:
    """推送后取该任务在中枢的最大事件 id（用于识别本次推送产生的中枢回声事件）。"""
    path = "/api/v1/tasks/" + urllib.parse.quote(key, safe="") + "/events?limit=1000"
    st, res = _request(settings, "GET", path)
    items = res.get("items") if isinstance(res, dict) else None
    if st == 200 and isinstance(items, list):
        ids = [_int(e.get("id")) for e in items if isinstance(e, dict)]
        return max(ids or [0])
    return 0


def _hub_prio_to_tc(value: Any) -> str:
    return HUB_PRIORITY_TO_TC.get(_int(value, 2), "P2")


def _norm_ts(value: Any, fallback: str) -> str:
    dt = S.parse_dt(str(value or "").strip() or None)
    if dt is None:
        return fallback
    return dt.isoformat(timespec="seconds")


def _who_newer(local: dict[str, Any], hub: dict[str, Any]) -> str:
    """比较两侧 updated_at（秒级容差 1s）：local / hub / same（无法解析按 hub 为准）。"""
    lt = S.parse_dt(str(local.get("updated_at") or "").strip() or None)
    ht = S.parse_dt(str(hub.get("updated_at") or "").strip() or None)
    if lt is None or ht is None:
        return "hub"
    diff = (lt - ht).total_seconds()
    if diff > 1.0:
        return "local"
    if diff < -1.0:
        return "hub"
    return "same"


def _local_wire(t: dict[str, Any]) -> dict[str, Any]:
    """任务中心任务 → 与中枢一致的字段线格式（键名即中枢字段名）。"""
    return {
        "title": _trim(t.get("title"), 200),
        "spec": _trim(t.get("description"), 4000),
        "status": t.get("status") if t.get("status") in D.STATUS_META else D.TODO,
        "owner": _trim(t.get("assignee"), 32),
        "reviewer": _trim(t.get("reviewer"), 32),
        "priority": TC_PRIORITY_TO_HUB.get(str(t.get("priority") or "P2"), 2),
        "due": _trim(t.get("due_at"), 32),
        "tags": _trim(",".join(t.get("tags") or []), 200),
        "write_scope": list(t.get("write_scope") or []),
        "depends_on": list(t.get("depends_on") or []),
        "base_commit": _trim(t.get("base_commit"), 64),
    }


def _hub_wire(h: dict[str, Any]) -> dict[str, Any]:
    """中枢任务 → 同一字段线格式（用于差异比较与回填）。"""
    return {
        "title": _trim(h.get("title"), 200),
        "spec": _trim(h.get("spec"), 4000),
        "status": h.get("status") if h.get("status") in D.STATUS_META else D.TODO,
        "owner": _trim(h.get("owner"), 32),
        "reviewer": _trim(h.get("reviewer"), 32),
        "priority": _int(h.get("priority"), 2),
        "due": _trim(h.get("due"), 32),
        "tags": _trim(h.get("tags"), 200),
        "write_scope": _str_list(h.get("write_scope")),
        "depends_on": _str_list(h.get("depends_on")),
        "base_commit": _trim(h.get("base_commit"), 64),
    }


def _push_changes(local: dict[str, Any], hub: dict[str, Any]) -> dict[str, Any]:
    """本地相对中枢的差异（值为本地线格式，用于推送 PATCH/POST）。"""
    lw, hw = _local_wire(local), _hub_wire(hub)
    return {k: lw[k] for k in lw if lw[k] != hw[k]}


def _pull_changes(local: dict[str, Any], hub: dict[str, Any]) -> dict[str, Any]:
    """中枢相对本地的差异（值为中枢线格式，用于回填本地）。"""
    lw, hw = _local_wire(local), _hub_wire(hub)
    return {k: hw[k] for k in hw if lw[k] != hw[k]}


# ---------------------------------------------------------------------------
# HTTP（中枢 API）
# ---------------------------------------------------------------------------
def _request(settings: Settings, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 15.0) -> tuple[int, dict[str, Any]]:
    url = (settings.hub_sync_url or "").rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json", "X-Actor": (settings.hub_sync_actor or SYNC_ACTOR_DEFAULT)}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if settings.hub_sync_token:
        headers["X-Hub-Token"] = settings.hub_sync_token
    elif settings.hub_sync_basic:
        headers["Authorization"] = "Basic " + base64.b64encode(settings.hub_sync_basic.encode("utf-8")).decode("ascii")
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw) if raw else {}
            except ValueError:
                return resp.status, {"raw": raw[:300]}
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {"error": "http_error", "message": raw[:300]}
        return exc.code, payload if isinstance(payload, dict) else {"error": "http_error"}
    except Exception as exc:  # 连接失败 / 超时
        return 0, {"error": "hub_unreachable", "message": f"{type(exc).__name__}: {exc}"[:300]}


def fetch_export(settings: Settings) -> dict[str, Any]:
    st, data = _request(settings, "GET", "/api/v1/export")
    if st == 0:
        raise S.AppError_("hub_unreachable", f"无法连接 V2 任务中枢（{settings.hub_sync_url}）：{data.get('message', '')}", 502)
    if st != 200:
        raise S.AppError_("hub_export_failed", f"V2 中枢导出失败（HTTP {st}：{data.get('error') or data.get('message') or ''}）", 502)
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise S.AppError_("hub_bad_export", "V2 中枢导出结构异常：缺少 tasks 列表", 502)
    return data


# ---------------------------------------------------------------------------
# 本地读取与映射
# ---------------------------------------------------------------------------
def _local_task(row: Any) -> dict[str, Any]:
    d = dict(row)
    for key in S.TASK_JSON_FIELDS:
        d[key] = S._clean_list(S._j(d.get(key), []))
    return d


def _read_state(db: Database) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], set[int], set[int], Any]:
    with db.read() as conn:
        tasks = {r["id"]: _local_task(r) for r in conn.execute("SELECT * FROM tasks").fetchall()}
        links = {r["task_id"]: dict(r) for r in conn.execute("SELECT * FROM hub_links").fetchall()}
        seen_ev = {int(r[0]) for r in conn.execute("SELECT hub_event_id FROM hub_seen_events").fetchall()}
        seen_acc = {int(r[0]) for r in conn.execute("SELECT hub_acceptance_id FROM hub_seen_acceptances").fetchall()}
        row = conn.execute("SELECT value FROM meta WHERE key='v2_import_at'").fetchone()
        import_at = S.parse_dt(row["value"]) if row and row["value"] else None
    return tasks, links, seen_ev, seen_acc, import_at


def _milestone_for(conn: Any, key: str) -> str | None:
    """把中枢任务编号归到任务中心里程碑（在既有里程碑集合内选择，缺失时回退第一条）。"""
    if key.startswith("T-"):
        prefs = ["MS-IMPROVE", "MS-HUB-V4"]
    elif key == "V2-TASK-HUB":
        prefs = ["MS-HUB-V4"]
    elif key.startswith(("W2-", "W3-")):
        prefs = ["MS-W2"]
    elif key.startswith(("M4", "M5", "M6")):
        prefs = ["MS-VERIFY"]
    elif "-03" in key:
        prefs = ["MS-R3", "MS-R4"]
    elif key.startswith(("M1-", "M2-", "M3-")):
        prefs = ["MS-R4", "MS-R3", "MS-VERIFY"]
    else:
        prefs = []
    existing = {r["id"] for r in conn.execute("SELECT id FROM milestones").fetchall()}
    for p in prefs:
        if p in existing:
            return p
    row = conn.execute("SELECT id FROM milestones ORDER BY sort_order, id LIMIT 1").fetchone()
    return row["id"] if row else None


def _insert_local_from_hub(conn: Any, key: str, h: dict[str, Any], ms_id: str, ts_now: str) -> None:
    w = _hub_wire(h)
    status = w["status"]
    created = _norm_ts(h.get("created_at"), ts_now)
    updated = _norm_ts(h.get("updated_at"), ts_now)
    started = created if status not in (D.TODO, D.CANCELLED) else None
    submitted = updated if status in (D.REVIEW, D.ACCEPTED, D.DONE) else None
    accepted = updated if status in (D.ACCEPTED, D.DONE) else None
    done = updated if status == D.DONE else None
    progress = 100 if status in (D.REVIEW, D.ACCEPTED, D.DONE) else 0
    assignee = w["owner"] or None
    reviewer = w["reviewer"] or None
    conn.execute(
        "INSERT INTO tasks(id, milestone_id, title, description, status, category, priority, assignee, reviewer, depends_on, write_scope, refs, tags,"
        " base_commit, sla_hours, due_at, progress, started_at, submitted_at, accepted_at, done_at, last_progress_at, blocked_reason, reject_reason,"
        " sort_order, version, source, created_at, created_by, updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            key, ms_id, w["title"] or key, w["spec"], status, D.infer_category(key), _hub_prio_to_tc(h.get("priority")),
            assignee, reviewer,
            json.dumps(w["depends_on"], ensure_ascii=False), json.dumps(w["write_scope"], ensure_ascii=False), "[]",
            json.dumps(_split_tags(w["tags"]), ensure_ascii=False), w["base_commit"], None, w["due"] or None,
            progress, started, submitted, accepted, done,
            updated if status not in (D.TODO, D.CANCELLED) else None,
            "", "", 0, 1, "v2-sync", created, _trim(h.get("created_by") or "W1", 32), updated,
        ),
    )


def _apply_hub_update(conn: Any, key: str, local: dict[str, Any], h: dict[str, Any], diff: dict[str, Any], ts_now: str, actor: str) -> dict[str, Any] | None:
    """把中枢有差异的字段回填本地：更新任务行并写 task.synced 事件；返回事件 dict。"""
    old_status = local.get("status") or D.TODO
    new_status = diff.get("status", old_status)
    if new_status not in D.STATUS_META:
        new_status = old_status
    hub_ts = _norm_ts(h.get("updated_at"), ts_now)
    updates: dict[str, Any] = {}
    if "title" in diff:
        updates["title"] = diff["title"] or local.get("title") or key
    if "spec" in diff:
        updates["description"] = diff["spec"]
    if "owner" in diff:
        updates["assignee"] = diff["owner"] or None
    if "reviewer" in diff:
        updates["reviewer"] = diff["reviewer"] or None
    if "priority" in diff:
        updates["priority"] = _hub_prio_to_tc(h.get("priority"))
    if "due" in diff:
        updates["due_at"] = diff["due"] or None
    if "tags" in diff:
        updates["tags"] = json.dumps(_split_tags(diff["tags"]), ensure_ascii=False)
    if "write_scope" in diff:
        updates["write_scope"] = json.dumps(diff["write_scope"], ensure_ascii=False)
    if "depends_on" in diff:
        updates["depends_on"] = json.dumps(diff["depends_on"], ensure_ascii=False)
    if "base_commit" in diff:
        updates["base_commit"] = diff["base_commit"]
    status_changed = new_status != old_status
    if status_changed:
        updates["status"] = new_status
        if new_status in (D.STARTED, D.BLOCKED) and not local.get("started_at"):
            updates["started_at"] = hub_ts
        if new_status in (D.REVIEW, D.ACCEPTED, D.DONE):
            updates["progress"] = 100
            updates["submitted_at"] = local.get("submitted_at") or hub_ts
            updates["last_progress_at"] = hub_ts
        if new_status in (D.ACCEPTED, D.DONE):
            updates["accepted_at"] = local.get("accepted_at") or hub_ts
        if new_status == D.DONE:
            updates["done_at"] = local.get("done_at") or hub_ts
        if new_status == D.CANCELLED:
            updates["last_progress_at"] = local.get("last_progress_at")
    updates["updated_at"] = hub_ts
    updates["version"] = int(local.get("version") or 1) + 1
    sets = ", ".join(f"{k}=?" for k in updates)
    conn.execute(f"UPDATE tasks SET {sets} WHERE id=?", (*updates.values(), key))

    parts: list[str] = []
    if status_changed:
        parts.append(
            f"状态 {D.STATUS_META.get(old_status, {}).get('label', old_status)} → {D.STATUS_META.get(new_status, {}).get('label', new_status)}"
        )
    other = sorted(k for k in diff if k != "status")
    if other:
        parts.append("字段：" + ",".join(other))
    message = "中枢同步：" + ("；".join(parts) if parts else "字段回填")
    return S._append_event(
        conn, type="task.synced", entity_type="task", entity_id=key, task_id=key, actor=actor,
        from_status=old_status if status_changed else None, to_status=new_status if status_changed else None,
        message=message,
        data={
            "source": "v2-hub", "direction": "pull", "fields": sorted(diff),
            "hub_updated_at": str(h.get("updated_at") or ""), "hub_version": h.get("version"),
        },
        ts=ts_now,
    )


# ---------------------------------------------------------------------------
# 同步主流程
# ---------------------------------------------------------------------------
def _apply(
    db: Database,
    broker: EventBroker | None,
    settings: Settings,
    export: dict[str, Any],
    *,
    actor: str | None,
    publish: Callable[[dict[str, Any]], None] | None,
) -> dict[str, Any]:
    ts_now = S.now_iso()
    hub_all = [t for t in export.get("tasks") or [] if isinstance(t, dict)]
    hub_by_key: dict[str, dict[str, Any]] = {}
    key_by_hub_id: dict[int, str] = {}
    for h in hub_all:
        key = str(h.get("key") or "").strip()
        if not key:
            continue
        hub_by_key[key] = h
        if h.get("id") is not None:
            key_by_hub_id[_int(h.get("id"))] = key
    export_events = [e for e in export.get("events") or [] if isinstance(e, dict)]
    export_accs = [a for a in export.get("acceptances") or [] if isinstance(a, dict)]
    export_max_event = max([_int(e.get("id")) for e in export_events] or [0])

    local_tasks, links, _, _, import_at = _read_state(db)
    sync_actor = (actor or settings.hub_sync_actor or SYNC_ACTOR_DEFAULT).strip() or SYNC_ACTOR_DEFAULT

    # 1) 决策：本地新建/修改 → 推送候选
    push_candidates: list[str] = []
    for key in sorted(local_tasks):
        t = local_tasks[key]
        h = hub_by_key.get(key)
        if h is None:
            push_candidates.append(key)
            continue
        if not _push_changes(t, h):
            continue
        if _who_newer(t, h) == "local":
            push_candidates.append(key)

    # 2) 推送（HTTP，不在写锁内）
    warnings: list[dict[str, Any]] = []
    pushed_created = 0
    pushed_updated = 0
    pushed_keys: list[str] = []
    hub_after_push: dict[str, dict[str, Any]] = {}
    hub_force_pull: set[str] = set()
    push_ranges: dict[str, list[tuple[int, int]]] = {}  # key -> [(推送前 export 最大事件 id, 推送后该任务最大事件 id)]

    for key in push_candidates:
        t = local_tasks[key]
        h = hub_by_key.get(key)
        if h is None:
            payload = {**_local_wire(t), "key": key, "batch": BATCH_DEFAULT, "note": ""}
            payload["meta"] = {
                "taskcenter": {
                    "id": key,
                    "category": t.get("category") or D.META_CATEGORY,
                    "milestone_id": t.get("milestone_id") or "",
                    "source": t.get("source") or "manual",
                    "created_by": t.get("created_by") or "",
                    "sync_version": __version__,
                }
            }
            st, res = _request(settings, "POST", "/api/v1/tasks", payload)
            if st in (200, 201) and isinstance(res, dict) and res.get("key"):
                pushed_created += 1
                pushed_keys.append(key)
                hub_after_push[key] = res
                wm = _echo_watermark(settings, key)
                if wm > export_max_event:
                    push_ranges.setdefault(key, []).append((export_max_event, wm))
            else:
                warnings.append({"key": key, "action": "create", "status": st, "error": res.get("error"), "message": _trim(res.get("message"), 200)})
            continue

        changes = _push_changes(t, h)
        link = links.get(key) or {}
        body: dict[str, Any] = dict(changes)
        version = link.get("hub_version")
        if version is None:
            version = h.get("version")
        if version is not None:
            body["version"] = _int(version)
        path = "/api/v1/tasks/" + urllib.parse.quote(key, safe="")
        st, res = _request(settings, "PATCH", path, body)
        if st == 200 and isinstance(res, dict) and res.get("key"):
            pushed_updated += 1
            pushed_keys.append(key)
            hub_after_push[key] = res
            wm = _echo_watermark(settings, key)
            if wm > export_max_event:
                push_ranges.setdefault(key, []).append((export_max_event, wm))
        else:
            warnings.append({"key": key, "action": "update", "status": st, "error": res.get("error"), "message": _trim(res.get("message"), 200)})
            if st == 0:
                continue  # 网络不可达：本轮不做中枢覆盖
            # 以中枢为准：拉最新任务（失败则用导出副本）强制回填
            st2, h2 = _request(settings, "GET", path)
            if st2 == 200 and isinstance(h2, dict) and h2.get("key"):
                hub_after_push[key] = h2
            hub_force_pull.add(key)

    for key, h in hub_after_push.items():
        hub_by_key[key] = h
        if h.get("id") is not None:
            key_by_hub_id[_int(h.get("id"))] = key
    pushed_set = set(pushed_keys)

    # 3) 写事务：建本地新任务 → 回填更新 → 事件/验收导入 → 链接与摘要
    created_keys: list[str] = []
    updated_keys: list[str] = []
    n_events = 0
    n_accs = 0
    new_events: list[dict[str, Any]] = []

    with db.write() as conn:
        existing_before = {r["id"] for r in conn.execute("SELECT id FROM tasks").fetchall()}

        # 3.1 中枢有而本地无：本地新建
        for key in sorted(hub_by_key):
            if key in existing_before:
                continue
            ms_id = _milestone_for(conn, key)
            if not ms_id:
                warnings.append({"key": key, "action": "create_local", "error": "no_milestone", "message": "本地没有任何里程碑，无法同步任务"})
                continue
            _insert_local_from_hub(conn, key, hub_by_key[key], ms_id, ts_now)
            created_keys.append(key)

        # 3.2 中枢更新（或推送被拒后以中枢为准）：回填本地
        for key in sorted(hub_by_key):
            if key not in existing_before:
                continue
            h = hub_by_key[key]
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (key,)).fetchone()
            if row is None:
                continue
            local = _local_task(row)
            if key not in hub_force_pull and _who_newer(local, h) != "hub":
                continue
            diff = _pull_changes(local, h)
            if not diff:
                continue
            ev = _apply_hub_update(conn, key, local, h, diff, ts_now, sync_actor)
            updated_keys.append(key)
            if ev is not None:
                new_events.append(ev)

        local_keys_after = existing_before | set(created_keys)

        # 3.3 中枢事件导入（去重 + 基线 + 防回声）
        echo_win: dict[str, list[tuple[int, int]]] = {}
        for k, l in links.items():
            rng = _parse_ranges(l.get("echo_ranges"))
            if rng:
                echo_win[k] = rng
        for k, rngs in push_ranges.items():
            merged = _merge_ranges(echo_win.get(k, []) + list(rngs))
            echo_win[k] = merged
        for ev in sorted(export_events, key=lambda e: _int(e.get("id"))):
            hid = _int(ev.get("id"))
            if hid <= 0:
                continue
            if conn.execute("SELECT 1 FROM hub_seen_events WHERE hub_event_id=?", (hid,)).fetchone():
                continue
            key = key_by_hub_id.get(_int(ev.get("task_id")))
            if not key or key not in local_keys_after:
                conn.execute("INSERT OR IGNORE INTO hub_seen_events(hub_event_id, task_id, synced_at) VALUES(?,?,?)", (hid, key, ts_now))
                continue
            ev_ts_iso = _norm_ts(ev.get("ts"), ts_now)
            ev_ts = S.parse_dt(ev_ts_iso)
            if _in_ranges(echo_win.get(key, []), hid) or (key in pushed_set and hid > export_max_event):
                conn.execute("INSERT OR IGNORE INTO hub_seen_events(hub_event_id, task_id, synced_at) VALUES(?,?,?)", (hid, key, ts_now))
                continue
            if import_at is not None and key in existing_before and ev_ts is not None and ev_ts <= import_at:
                conn.execute("INSERT OR IGNORE INTO hub_seen_events(hub_event_id, task_id, synced_at) VALUES(?,?,?)", (hid, key, ts_now))
                continue
            kind = str(ev.get("kind") or "comment")
            meta_ev = ev.get("meta") if isinstance(ev.get("meta"), dict) else {}
            if meta_ev.get("acceptance_id"):
                # 中枢写验收记录时附带的那条 note 事件：验收记录已由 acceptances 导入为 task.acceptance，跳过避免重复
                conn.execute("INSERT OR IGNORE INTO hub_seen_events(hub_event_id, task_id, synced_at) VALUES(?,?,?)", (hid, key, ts_now))
                continue
            body_text, _ = R.redact_text(str(ev.get("body") or "")[:4000])
            etype = HUB_KIND_EVENT.get(kind, "task.comment")
            frm, to = meta_ev.get("from"), meta_ev.get("to")
            if etype == "task.transitioned" and (not frm or not to):
                m = re.search(r"(\w+)\s*->\s*(\w+)", body_text)
                if m:
                    frm, to = m.group(1), m.group(2)
            if frm not in D.STATUS_META:
                frm = None
            if to not in D.STATUS_META:
                to = None
            ev2 = S._append_event(
                conn, type=etype, entity_type="task", entity_id=key, task_id=key,
                actor=_trim(ev.get("actor") or sync_actor, 32), from_status=frm, to_status=to,
                message=body_text or f"[中枢事件 #{hid} {kind}]",
                data={"source": "v2-hub", "hub_event_id": hid, "hub_kind": kind, "hub_meta": meta_ev},
                ts=ev_ts_iso,
            )
            conn.execute("INSERT OR IGNORE INTO hub_seen_events(hub_event_id, task_id, synced_at) VALUES(?,?,?)", (hid, key, ts_now))
            new_events.append(ev2)
            n_events += 1

        # 3.4 中枢验收记录导入（按 acceptance id 去重）
        for acc in sorted(export_accs, key=lambda a: _int(a.get("id"))):
            aid = _int(acc.get("id"))
            if aid <= 0:
                continue
            if conn.execute("SELECT 1 FROM hub_seen_acceptances WHERE hub_acceptance_id=?", (aid,)).fetchone():
                continue
            key = key_by_hub_id.get(_int(acc.get("task_id")))
            if not key or key not in local_keys_after:
                conn.execute("INSERT OR IGNORE INTO hub_seen_acceptances(hub_acceptance_id, task_id, synced_at) VALUES(?,?,?)", (aid, key, ts_now))
                continue
            verdict = _trim(acc.get("verdict"), 32)
            reviewer = _trim(acc.get("reviewer"), 32)
            summary = _trim(acc.get("summary"), 1000)
            acc_ts = _norm_ts(acc.get("ts"), ts_now)
            msg = f"验收记录：{verdict}" + (f"（{reviewer}）" if reviewer else "") + (f"：{summary}" if summary else "")
            ev2 = S._append_event(
                conn, type="task.acceptance", entity_type="task", entity_id=key, task_id=key,
                actor=reviewer or sync_actor, message=msg,
                data={
                    "source": "v2-hub", "hub_acceptance_id": aid, "verdict": verdict, "reviewer": reviewer,
                    "summary": summary, "patch_sha256": _trim(acc.get("patch_sha256"), 128),
                    "manifest_sha256": _trim(acc.get("manifest_sha256"), 128),
                    "meta": acc.get("meta") if isinstance(acc.get("meta"), dict) else {},
                },
                ts=acc_ts,
            )
            conn.execute("INSERT OR IGNORE INTO hub_seen_acceptances(hub_acceptance_id, task_id, synced_at) VALUES(?,?,?)", (aid, key, ts_now))
            new_events.append(ev2)
            n_accs += 1

        # 3.5 新建任务若没有任何事件，补一条来源事件（保证时间线非空）
        for key in created_keys:
            has = conn.execute("SELECT 1 FROM events WHERE task_id=? LIMIT 1", (key,)).fetchone()
            if has:
                continue
            h = hub_by_key.get(key) or {}
            ev2 = S._append_event(
                conn, type="task.created", entity_type="task", entity_id=key, task_id=key, actor=sync_actor,
                message=f"从中枢同步创建任务：{key}（{_hub_wire(h)['title']}）",
                data={"source": "v2-hub", "hub_id": h.get("id"), "hub_version": h.get("version")},
                ts=_norm_ts(h.get("updated_at"), ts_now),
            )
            new_events.append(ev2)
            n_events += 1

        # 3.6 更新 hub_links（每任务的上次对齐版本/中枢版本）
        links_after = 0
        for key, h in hub_by_key.items():
            if key not in local_keys_after:
                continue
            row = conn.execute("SELECT version FROM tasks WHERE id=?", (key,)).fetchone()
            if row is None:
                continue
            local_ver = _int(row["version"], 1)
            hub_ver = _int(h.get("version")) or None
            hub_upd = _norm_ts(h.get("updated_at"), ts_now)
            hub_id = _int(h.get("id")) or None
            prev = conn.execute("SELECT * FROM hub_links WHERE task_id=?", (key,)).fetchone()
            ranges = _parse_ranges(prev["echo_ranges"] if prev is not None else None)
            if key in push_ranges:
                ranges = _merge_ranges(ranges + list(push_ranges[key]))
            # 已全部落 seen 的旧窗口直接清掉，窗口列表保持有界
            ranges = [r for r in ranges if not _range_all_seen(conn, r[0], r[1])]
            ranges_json = json.dumps([[f, t] for f, t in ranges])
            if prev is None:
                conn.execute(
                    "INSERT INTO hub_links(task_id, hub_id, hub_version, hub_updated_at, pushed_version, echo_ranges, last_sync_at) VALUES(?,?,?,?,?,?,?)",
                    (key, hub_id, hub_ver, hub_upd, local_ver, ranges_json, ts_now),
                )
            else:
                conn.execute(
                    "UPDATE hub_links SET hub_id=?, hub_version=?, hub_updated_at=?, pushed_version=?, echo_ranges=?, last_sync_at=? WHERE task_id=?",
                    (hub_id or prev["hub_id"], hub_ver, hub_upd, local_ver, ranges_json, ts_now, key),
                )
            links_after += 1

        local_total = conn.execute("SELECT COUNT(*) AS n FROM tasks").fetchone()["n"]
        summary: dict[str, Any] = {
            "ok": True,
            "hub_url": settings.hub_sync_url,
            "actor": sync_actor,
            "exported_at": export.get("exported_at"),
            "hub_schema": export.get("schema_version"),
            "hub_tasks": len(hub_by_key),
            "local_tasks": int(local_total),
            "links": links_after,
            "pulled": {
                "created": len(created_keys),
                "created_keys": sorted(created_keys)[:30],
                "updated": len(updated_keys),
                "updated_keys": sorted(updated_keys)[:30],
                "events": n_events,
                "acceptances": n_accs,
            },
            "pushed": {
                "created": pushed_created,
                "updated": pushed_updated,
                "keys": sorted(pushed_keys)[:30],
            },
            "warnings": warnings[:20],
            "synced_at": ts_now,
            "version": __version__,
        }
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('hub_sync_last', ?)", (json.dumps(summary, ensure_ascii=False),))

    # 4) 推送新事件（事务外；同步在 worker 线程时由调用方提供线程安全 publish）
    for ev in new_events:
        payload = S._event_to_payload(ev)
        try:
            if publish is not None:
                publish(payload)
            elif broker is not None:
                broker.publish(payload)
        except Exception:  # pragma: no cover - SSE 广播失败不影响同步结果
            pass
    return summary


def sync(
    db: Database,
    broker: EventBroker | None,
    settings: Settings,
    actor: str | None = None,
    *,
    publish: Callable[[dict[str, Any]], None] | None = None,
    wait_timeout: float = 25.0,
) -> dict[str, Any]:
    """执行一次双向对齐；未配置中枢地址抛 409 hub_not_configured；并发时按 wait_timeout（0=不等待）。"""
    if not (settings.hub_sync_url or "").strip():
        raise S.AppError_("hub_not_configured", "未配置 V2 中枢地址（环境变量 TASK_CENTER_HUB_URL 或 data/hub_sync.json 的 url）", 409)
    if wait_timeout and wait_timeout > 0:
        acquired = _SYNC_LOCK.acquire(timeout=wait_timeout)
    else:
        acquired = _SYNC_LOCK.acquire(blocking=False)
    if not acquired:
        if wait_timeout and wait_timeout > 0:
            raise S.AppError_("hub_sync_busy", "已有 V2 中枢同步在进行中，请稍后重试", 409)
        return {"ok": False, "skipped": "busy", "synced_at": S.now_iso()}
    try:
        export = fetch_export(settings)
        return _apply(db, broker, settings, export, actor=actor, publish=publish)
    finally:
        _SYNC_LOCK.release()


def status(db: Database, settings: Settings) -> dict[str, Any]:
    """同步状态：配置（不暴露令牌）、链接数、未链接任务数、上次同步摘要。"""
    with db.read() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key='hub_sync_last'").fetchone()
        links = conn.execute("SELECT COUNT(*) AS n FROM hub_links").fetchone()["n"]
        tasks_n = conn.execute("SELECT COUNT(*) AS n FROM tasks").fetchone()["n"]
        unlinked = conn.execute("SELECT COUNT(*) AS n FROM tasks WHERE id NOT IN (SELECT task_id FROM hub_links)").fetchone()["n"]
        imported_at = conn.execute("SELECT value FROM meta WHERE key='v2_import_at'").fetchone()
    last_sync = None
    if row and row["value"]:
        try:
            last_sync = json.loads(row["value"])
        except ValueError:
            last_sync = None
    return {
        "configured": bool((settings.hub_sync_url or "").strip()),
        "hub_url": (settings.hub_sync_url or "").strip(),
        "actor": settings.hub_sync_actor or SYNC_ACTOR_DEFAULT,
        "auth_mode": "token" if settings.hub_sync_token else ("basic" if settings.hub_sync_basic else "none"),
        "interval_s": float(settings.hub_sync_interval or 0.0),
        "tasks": int(tasks_n),
        "links": int(links),
        "unlinked_tasks": int(unlinked),
        "v2_import_at": (imported_at["value"] if imported_at else None),
        "last_sync": last_sync,
        "now": S.now_iso(),
        "version": __version__,
    }
