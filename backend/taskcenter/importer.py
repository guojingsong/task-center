"""从 V2 现有快照导入任务中心（只读 V2 文件，不修改 V2 任何内容）。

数据来源（全部只读）：
  _runtime/plan/tasks_export.json    任务中枢快照（14 条任务 + 39 条事件）
  _runtime/plan/roster.json          花名册（执行体机器 / 调度器 / pending 状态）
  _runtime/deliveries/<包>/          STARTED / report / evidence / DONE 文件（推定进度与时间）
  _runtime/dispatch/<包>.md          仅用于核对包是否存在（不解析散文）

历史数据的兼容处理（各轮 evidence.json 的 criteria 字段长期漂移）：
  * criteria 为数组时逐项提取验收项：文本取 text/criterion/requirement/item/task/title 中
    首个非空字段；status 缺省视为执行体已声明完成（covered），明确为 partial/open 等视为未完成；
  * 无验收项的已开工任务：按交付目录里的文件推定进度（有 report/evidence=80%，仅 STARTED=10%）。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__, domain as D, service as S
from .db import Database
from .seed import seed_agents

MAINLINES = [
    {"id": "ML-EXEC", "name": "RS 交付执行线", "description": "RS 代码交付：网关（M1）、观测（M2）、契约（M3）、核验与深筛", "color": "#3451b2", "owner": "W1", "sort_order": 1},
    {"id": "ML-REV", "name": "独立复核线", "description": "W2 独立复核与 W3 承接复核", "color": "#0f766e", "owner": "W1", "sort_order": 2},
    {"id": "ML-HUB", "name": "任务中枢与治理", "description": "任务中枢、看板与治理基础设施", "color": "#b45309", "owner": "W1", "sort_order": 3},
]

MILESTONES = [
    {"id": "MS-R3", "mainline_id": "ML-EXEC", "name": "第三轮 · 网关 / 观测 / 契约收口", "description": "M1-03、M2-03、M3-03：第三轮交付包", "sort_order": 1},
    {"id": "MS-R4", "mainline_id": "ML-EXEC", "name": "第四轮 · 环境装配与观测收口", "description": "M1-04、M2-04、M3-04：第四轮交付包", "sort_order": 2},
    {"id": "MS-VERIFY", "mainline_id": "ML-EXEC", "name": "核验与深筛批次（M4 / M5 / M6）", "description": "M4 31 张 verified 卡核验、M5 32 张卡核验、M6 65 项深筛", "sort_order": 3},
    {"id": "MS-W2", "mainline_id": "ML-REV", "name": "W2 独立复核批次", "description": "承接 W3-TASK-01 的三批复核（M1-01 / M2-01 / M3-01）", "sort_order": 1},
    {"id": "MS-HUB-V4", "mainline_id": "ML-HUB", "name": "任务中枢 v4.0", "description": "SQLite 任务库 + REST API + 公网任务看板", "sort_order": 1},
]

PRIORITY_MAP = {0: "P0", 1: "P1", 2: "P2", 3: "P3"}


def _classify(key: str) -> str:
    if key == "V2-TASK-HUB":
        return "MS-HUB-V4"
    if key.startswith(("W2-", "W3-")):
        return "MS-W2"
    if key.startswith(("M4", "M5", "M6")):
        return "MS-VERIFY"
    if "-03" in key:
        return "MS-R3"
    return "MS-R4"


def _reviewer_for(milestone_id: str) -> str:
    return "W1" if milestone_id in ("MS-W2", "MS-HUB-V4") else "W2"


def _local_dt(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def _norm_iso(value: str | None) -> str:
    if not value:
        return S.now_iso()
    dt = S.parse_dt(value)
    return dt.isoformat(timespec="seconds") if dt else S.now_iso()


def _summarize(value: Any, limit: int = 180) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        parts = []
        for item in value[:5]:
            if isinstance(item, dict):
                parts.append(str(item.get("file") or item.get("test") or item.get("name") or json.dumps(item, ensure_ascii=False))[:90])
            else:
                parts.append(str(item)[:90])
        text = "; ".join(parts)
        if len(value) > 5:
            text += f" …(+{len(value) - 5})"
        return text[:limit]
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)[:limit]
    return str(value)[:limit]


CRITERIA_TEXT_KEYS = ("text", "task", "requirement", "criterion", "item", "title", "desc", "description")
CRITERIA_TODO_STATUS = {"todo", "uncovered", "open", "pending", "partial", "blocked", "fail", "failed"}


def extract_criteria(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    """兼容各轮 evidence.json 的 criteria 结构，抽取验收项。"""
    raw = evidence.get("criteria")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
            if text:
                out.append({"title": text[:260], "status": "done", "evidence": "导入自 V2 evidence.json（字符串判据）"})
            continue
        if not isinstance(item, dict):
            continue
        text = ""
        for key in CRITERIA_TEXT_KEYS:
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                text = val.strip()
                break
        if not text:
            continue
        st_raw = str(item.get("status") or "").strip().lower()
        done = st_raw not in CRITERIA_TODO_STATUS
        parts: list[str] = []
        impl = item.get("impl") or item.get("implementation") or item.get("code") or item.get("file") or item.get("files")
        if impl:
            parts.append("实现：" + _summarize(impl, 160))
        tests = item.get("tests") or item.get("test")
        if tests:
            parts.append("测试：" + _summarize(tests, 140))
        if st_raw:
            parts.append(f"状态：{st_raw}")
        out.append({"title": text[:260], "status": "done" if done else "todo", "evidence": "；".join(parts)[:420] or "导入自 V2 evidence.json"})
    return out


def scan_delivery(deliveries: Path, key: str) -> dict[str, Any]:
    d = deliveries / key
    info: dict[str, Any] = {
        "exists": d.is_dir(),
        "files": [],
        "last_activity": None,
        "started_at": None,
        "has_report": False,
        "has_evidence": False,
        "has_done": False,
        "has_blocked": False,
    }
    if not d.is_dir():
        return info
    mtimes: list[float] = []
    for p in d.iterdir():
        if p.is_file():
            info["files"].append(p.name)
            mtimes.append(p.stat().st_mtime)
            if p.name == "report.md":
                info["has_report"] = True
            elif p.name == "evidence.json":
                info["has_evidence"] = True
            elif p.name == "DONE":
                info["has_done"] = True
            elif p.name == "BLOCKED.md":
                info["has_blocked"] = True
            elif p.name == "STARTED":
                try:
                    text = p.read_text(encoding="utf-8", errors="ignore")
                    m = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", text)
                    if m:
                        info["started_at"] = _norm_iso(f"{m.group(1)} {m.group(2)}:00")
                    else:
                        info["started_at"] = _local_dt(p.stat().st_mtime)
                except Exception:
                    info["started_at"] = _local_dt(p.stat().st_mtime)
    info["last_activity"] = _local_dt(max(mtimes)) if mtimes else None
    return info


def _load_evidence(deliveries: Path, key: str) -> dict[str, Any]:
    p = deliveries / key / "evidence.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def import_v2(v2_root: str | Path, db_path: str | Path, *, reset: bool = True) -> dict[str, Any]:
    root = Path(v2_root).resolve()
    export_path = root / "_runtime" / "plan" / "tasks_export.json"
    if not export_path.is_file():
        raise FileNotFoundError(f"未找到 V2 任务快照：{export_path}")
    export = json.loads(export_path.read_text(encoding="utf-8"))
    tasks = export.get("tasks") or []
    export_events = export.get("events") or []
    deliveries = root / "_runtime" / "deliveries"
    dispatch = root / "_runtime" / "dispatch"
    roster_path = root / "_runtime" / "plan" / "roster.json"
    roster = json.loads(roster_path.read_text(encoding="utf-8")) if roster_path.is_file() else {"roles": []}

    db_file = Path(db_path)
    if reset:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(db_file) + suffix)
            if candidate.exists():
                candidate.unlink()
    db = Database(db_file)
    ts_import = S.now_iso()

    # 执行体：默认清单，并用 roster 补齐名称/机器/待建标记
    seed_agents(db, None)
    roster_roles = {str(r.get("id")): r for r in roster.get("roles", []) if isinstance(r, dict)}
    with db.write() as conn:
        for idx in range(1, 7):
            r = roster_roles.get(f"M{idx}")
            if not r:
                continue
            note = "云电脑定时任务待建（roster pending）" if r.get("pending") else "roster 已登记"
            conn.execute(
                "UPDATE agents SET machine=?, scheduler=?, note=?, updated_at=? WHERE id=?",
                (str(r.get("machine") or ""), str(r.get("scheduler") or "marvis"), note, ts_import, f"mavis-{idx}"),
            )
        for aid in ("W1", "W2", "W3"):
            r = roster_roles.get(aid)
            if r:
                conn.execute("UPDATE agents SET machine=?, scheduler=?, updated_at=? WHERE id=?", (str(r.get("machine") or ""), str(r.get("scheduler") or ""), ts_import, aid))

    stats = {"mainlines": 0, "milestones": 0, "tasks": 0, "subtasks": 0, "subtasks_done": 0, "events": 0, "agents": len(db_agents(db))}

    with db.write() as conn:
        for ml in MAINLINES:
            conn.execute(
                "INSERT INTO mainlines(id, name, description, color, owner, sort_order, archived, created_at, updated_at) VALUES(?,?,?,?,?,?,0,?,?)",
                (ml["id"], ml["name"], ml["description"], ml["color"], ml["owner"], ml["sort_order"], ts_import, ts_import),
            )
            stats["mainlines"] += 1
        for ms in MILESTONES:
            conn.execute(
                "INSERT INTO milestones(id, mainline_id, name, description, sort_order, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                (ms["id"], ms["mainline_id"], ms["name"], ms["description"], ms["sort_order"], ts_import, ts_import),
            )
            stats["milestones"] += 1

        key_by_numeric_id: dict[int, str] = {}
        for t in sorted(tasks, key=lambda x: (x.get("id") or 0)):
            key = str(t.get("key") or "").strip()
            if not key:
                continue
            key_by_numeric_id[int(t.get("id"))] = key
            ms_id = _classify(key)
            status = str(t.get("status") or "todo")
            if status not in D.STATUS_META:
                status = "todo"
            delivery = scan_delivery(deliveries, key)
            evidence = _load_evidence(deliveries, key)
            crit = extract_criteria(evidence)
            created = _norm_iso(t.get("created_at"))
            updated = _norm_iso(t.get("updated_at"))
            started_at = delivery["started_at"] or (created if status not in ("todo", "cancelled") else None)
            submitted_at = (delivery["last_activity"] if status in ("review", "accepted", "done") and delivery["has_done"] else None)
            if status == "review" and not submitted_at:
                submitted_at = updated
            accepted_at = updated if status in ("accepted", "done") else None
            done_at = updated if status == "done" else None
            total = len(crit)
            done_n = sum(1 for c in crit if c["status"] == "done")
            if total:
                progress = 100 if status in ("review", "accepted", "done") else round(done_n / total * 100)
            elif status in ("review", "accepted", "done"):
                progress = 100
            elif status == "started":
                progress = 80 if (delivery["has_report"] or delivery["has_evidence"]) else 10
            elif status == "rejected":
                progress = 60
            elif status == "blocked":
                progress = 30
            else:
                progress = 0
            last_progress = delivery["last_activity"] or updated
            assignee = t.get("owner") or t.get("slot") or None
            if assignee == "W3":
                assignee = "W3"
            priority = PRIORITY_MAP.get(int(t.get("priority") or 2), "P2")
            desc = str(t.get("spec") or "").strip()
            tags = [x for x in str(t.get("tags") or "").split(",") if x.strip()]
            source = "v2-import"
            category = D.infer_category(key)
            conn.execute(
                "INSERT INTO tasks(id, milestone_id, title, description, status, category, priority, assignee, reviewer, depends_on, write_scope, refs, tags,"
                " base_commit, sla_hours, due_at, progress, started_at, submitted_at, accepted_at, done_at, last_progress_at, blocked_reason, reject_reason,"
                " sort_order, version, source, created_at, created_by, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key, ms_id, str(t.get("title") or key), desc, status, category, priority, assignee, _reviewer_for(ms_id),
                    "[]", "[]", "[]", json.dumps(tags, ensure_ascii=False), "", None, t.get("due") or None,
                    progress, started_at, submitted_at, accepted_at, done_at, last_progress,
                    "", "", 0, 1, source, created, "W1", updated,
                ),
            )
            stats["tasks"] += 1
            for idx, c in enumerate(crit, start=1):
                sid = f"{key}.AC{idx}"
                sub_status = "done" if c["status"] == "done" else "todo"
                conn.execute(
                    "INSERT INTO subtasks(id, task_id, title, description, status, evidence, done_at, done_by, sort_order, created_at, updated_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, key, c["title"], "", sub_status, c["evidence"], updated if sub_status == "done" else None, assignee if sub_status == "done" else None, idx, created, updated),
                )
                stats["subtasks"] += 1
                if sub_status == "done":
                    stats["subtasks_done"] += 1
            if total:
                payload = json.dumps({"fields": ["subtasks"], "imported_criteria": total, "done": done_n}, ensure_ascii=False)
                conn.execute(
                    "INSERT INTO events(ts, type, entity_type, entity_id, task_id, actor, message, data) VALUES(?,?,?,?,?,?,?,?)",
                    (ts_import, "task.updated", "task", key, key, "W1", f"从 V2 交付证据导入验收项 {total} 项（执行体声明完成 {done_n} 项）", payload),
                )
                stats["events"] += 1

        # 历史事件（按导出顺序保序写入；未知任务或重复 created 跳过）
        history = sorted(export_events, key=lambda e: (str(e.get("ts") or ""), int(e.get("id") or 0)))
        seen_created: set[str] = set()
        for e in history:
            key = key_by_numeric_id.get(int(e.get("task_id") or 0))
            if not key:
                continue
            kind = str(e.get("kind") or "comment")
            body = str(e.get("body") or "")
            meta = e.get("meta") if isinstance(e.get("meta"), dict) else {}
            ts = _norm_iso(e.get("ts"))
            actor = str(e.get("actor") or "W1")
            etype, frm, to = "task.comment", None, None
            if kind == "created":
                if key in seen_created:
                    continue
                seen_created.add(key)
                etype = "task.created"
            elif kind == "status_change":
                etype = "task.transitioned"
                frm = meta.get("from")
                to = meta.get("to")
                if not frm or not to:
                    m = re.search(r"(\w+)\s*->\s*(\w+)", body)
                    if m:
                        frm, to = m.group(1), m.group(2)
            elif kind == "progress":
                etype = "task.progress"
            data = json.dumps({"source": "v2-import", "original_kind": kind, "meta": meta}, ensure_ascii=False)
            conn.execute(
                "INSERT INTO events(ts, type, entity_type, entity_id, task_id, actor, from_status, to_status, message, data) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (ts, etype, "task", key, key, actor, frm, to, body, data),
            )
            stats["events"] += 1

        # 为缺事件的任务补一条快照事件，保证时间线非空
        for t in tasks:
            key = str(t.get("key") or "").strip()
            if not key:
                continue
            has_created = conn.execute("SELECT 1 FROM events WHERE task_id=? AND type='task.created'", (key,)).fetchone()
            if not has_created:
                conn.execute(
                    "INSERT INTO events(ts, type, entity_type, entity_id, task_id, actor, message, data) VALUES(?,?,?,?,?,?,?,?)",
                    (_norm_iso(t.get("created_at")), "task.created", "task", key, key, "W1", f"导入 V2 快照：创建任务 {key}", json.dumps({"source": "v2-import"})),
                )
                stats["events"] += 1
            has_transition = conn.execute("SELECT 1 FROM events WHERE task_id=? AND type='task.transitioned' AND to_status=?", (key, t.get("status"))).fetchone()
            if not has_transition and t.get("status") != "todo":
                conn.execute(
                    "INSERT INTO events(ts, type, entity_type, entity_id, task_id, actor, message, data) VALUES(?,?,?,?,?,?,?,?)",
                    (_norm_iso(t.get("updated_at")), "task.transitioned", "task", key, key, "W1", f"导入 V2 快照：当前状态为「{D.STATUS_META.get(str(t.get('status')), {}).get('label', t.get('status'))}」", json.dumps({"source": "v2-import", "imported_status": t.get("status")}, ensure_ascii=False)),
                )
                stats["events"] += 1

        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('v2_import_at', ?)", (ts_import,))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('v2_source', ?)", (str(root),))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('importer_version', ?)", (__version__,))

    dispatch_pkgs = sorted(p.stem for p in dispatch.glob("*.md")) if dispatch.is_dir() else []
    return {
        "ok": True,
        "imported_at": ts_import,
        "v2_root": str(root),
        "db": str(db_file),
        "stats": stats,
        "dispatch_packages_seen": len(dispatch_pkgs),
        "exported_at": export.get("exported_at"),
    }


def db_agents(db: Database) -> list[str]:
    with db.read() as conn:
        return [r["id"] for r in conn.execute("SELECT id FROM agents ORDER BY id").fetchall()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 V2 现有快照导入任务中心")
    parser.add_argument("--v2-root", default=str(Path(__file__).resolve().parents[4]), help="云匠矩阵-V2.0 根目录")
    parser.add_argument("--db", default=str(Path(__file__).resolve().parents[2] / "data" / "taskcenter.db"), help="任务中心 SQLite 路径")
    parser.add_argument("--no-reset", action="store_true", help="保留现有库（默认重置重建）")
    args = parser.parse_args(argv)
    result = import_v2(args.v2_root, args.db, reset=not args.no_reset)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
