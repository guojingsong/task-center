"""任务三类（元工具 meta / 作业项目 project / 仓内工具 tool）测试。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from conftest import M1, OWNER

from taskcenter import domain as D
from taskcenter import importer as I
from taskcenter.db import SCHEMA_VERSION, Database


def _post(client, payload, headers=OWNER):
    resp = client.post("/api/v1/tasks", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["task"]


def _tree_tasks(client, **params):
    resp = client.get("/api/v1/tree", params=params)
    assert resp.status_code == 200, resp.text
    out = []
    for ml in resp.json()["mainlines"]:
        for ms in ml["children"]:
            out.extend(ms["children"])
    return resp.json(), out


# ---------------------------------------------------------------------------
# 元信息与默认值
# ---------------------------------------------------------------------------
def test_meta_lists_three_categories(client):
    meta = client.get("/api/v1/meta").json()
    cats = meta["categories"]
    assert [c["value"] for c in cats] == ["meta", "project", "tool"]
    for c in cats:
        assert c["label"] and c["color"].startswith("#") and c["desc"]


def test_task_defaults_to_meta_and_exposes_display_fields(client, task_payload):
    t = _post(client, task_payload)
    assert t["category"] == "meta"
    assert t["category_label"] == "元工具"
    assert t["category_color"] == D.CATEGORY_META["meta"]["color"]
    assert t["category_desc"]

    detail = client.get(f"/api/v1/tasks/{t['id']}").json()
    assert detail["task"]["category"] == "meta"
    assert detail["task"]["category_label"] == "元工具"


def test_create_task_with_category_and_event(client, task_payload):
    t = _post(client, {**task_payload, "id": "P-1", "category": "project"})
    assert t["category"] == "project"
    assert t["category_label"] == "作业项目"

    detail = client.get("/api/v1/tasks/P-1").json()
    created = [e for e in detail["events"] if e["type"] == "task.created"]
    assert created and "作业项目" in created[0]["message"]
    assert created[0]["data"].get("category") == "project"


def test_invalid_category_returns_422(client, task_payload):
    resp = client.post("/api/v1/tasks", json={**task_payload, "category": "nope"}, headers=OWNER)
    assert resp.status_code == 422
    assert resp.json()["error"] == "invalid_category"

    t = _post(client, task_payload)
    resp = client.patch(f"/api/v1/tasks/{t['id']}", json={"category": "unknown"}, headers=OWNER)
    assert resp.status_code == 422
    assert resp.json()["error"] == "invalid_category"


# ---------------------------------------------------------------------------
# 修改类别
# ---------------------------------------------------------------------------
def test_patch_category_updates_task_and_emits_event(client, task_payload):
    t = _post(client, task_payload)
    resp = client.patch(f"/api/v1/tasks/{t['id']}", json={"category": "tool"}, headers=OWNER)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    detail = body.get("task") or body
    assert detail["category"] == "tool"
    assert detail["category_label"] == "仓内工具"

    events = client.get(f"/api/v1/tasks/{t['id']}/events").json()["events"]
    updated = [e for e in events if e["type"] == "task.updated"]
    assert any("category" in e["message"] and "category" in (e["data"].get("fields") or []) for e in updated)

    # 相同值不产生变化
    resp = client.patch(f"/api/v1/tasks/{t['id']}", json={"category": "tool"}, headers=OWNER)
    assert resp.status_code == 422


def test_patch_category_requires_owner(client, task_payload):
    t = _post(client, task_payload)
    resp = client.patch(f"/api/v1/tasks/{t['id']}", json={"category": "tool"}, headers=M1)
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# 三类筛选
# ---------------------------------------------------------------------------
def test_tree_and_tasks_filter_by_category(client, task_payload):
    _post(client, {**task_payload, "id": "T-M", "title": "元工具任务"})
    _post(client, {**task_payload, "id": "T-P", "title": "作业项目任务", "category": "project"})
    _post(client, {**task_payload, "id": "T-T", "title": "仓内工具任务", "category": "tool"})

    full, all_tasks = _tree_tasks(client)
    assert {t["id"] for t in all_tasks} == {"T-M", "T-P", "T-T"}
    assert full["stats"]["total"] == 3

    _, tool_tasks = _tree_tasks(client, category="tool")
    assert [t["id"] for t in tool_tasks] == ["T-T"]

    _, proj_tasks = _tree_tasks(client, category="project")
    assert [t["id"] for t in proj_tasks] == ["T-P"]

    # category=all 等价于不过滤
    _, all_again = _tree_tasks(client, category="all")
    assert len(all_again) == 3

    # 类别标签参与关键字搜索
    _, by_q = _tree_tasks(client, q="仓内工具")
    assert [t["id"] for t in by_q] == ["T-T"]

    resp = client.get("/api/v1/tasks", params={"category": "project"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["items"][0]["id"] == "T-P"
    assert data["items"][0]["category"] == "project"


def test_summary_by_category(client, task_payload):
    _post(client, {**task_payload, "id": "S-M1"})
    _post(client, {**task_payload, "id": "S-M2", "category": "meta"})
    _post(client, {**task_payload, "id": "S-P", "category": "project"})
    t = _post(client, {**task_payload, "id": "S-T", "category": "tool"})
    # S-T 进入 started，便于校验按状态细分
    r = client.post(f"/api/v1/tasks/{t['id']}/transition", json={"to": "started"}, headers=OWNER)
    assert r.status_code == 200, r.text

    s = client.get("/api/v1/summary").json()
    by_cat = {c["category"]: c for c in s["by_category"]}
    assert list(by_cat) == ["meta", "project", "tool"]
    assert by_cat["meta"]["total"] == 2
    assert by_cat["meta"]["by_status"]["todo"] == 2
    assert by_cat["project"]["total"] == 1
    assert by_cat["tool"]["total"] == 1
    assert by_cat["tool"]["by_status"]["started"] == 1
    for c in s["by_category"]:
        assert set(c["by_status"]) == set(D.STATUS_ORDER)
        assert sum(c["by_status"].values()) == c["total"]
    assert sum(c["total"] for c in s["by_category"]) == s["totals"]["tasks"]
    assert by_cat["project"]["color"] == D.CATEGORY_META["project"]["color"]
    assert by_cat["project"]["label"] == "作业项目"


# ---------------------------------------------------------------------------
# 历史回填与旧库迁移
# ---------------------------------------------------------------------------
def test_infer_category_rules():
    assert D.infer_category("M4-01") == "meta"
    assert D.infer_category("M5-01") == "meta"
    assert D.infer_category("M6-01") == "meta"
    assert D.infer_category("W2-REV-M1-01") == "meta"
    assert D.infer_category("W3-ACCEPT-01") == "meta"
    assert D.infer_category("M1-03") == "tool"
    assert D.infer_category("M2-04") == "tool"
    assert D.infer_category("M3-03") == "tool"
    assert D.infer_category("V2-TASK-HUB") == "tool"
    assert D.infer_category("V2-TASK-HUB-2") == "tool"
    assert D.infer_category("ANY-RANDOM") == "meta"


def test_normalize_category():
    assert D.normalize_category(None) == "meta"
    assert D.normalize_category("") == "meta"
    assert D.normalize_category(" tool ") == "tool"
    assert D.normalize_category("PROJECT") == "project"
    try:
        D.normalize_category("bad")
    except D.AppError as exc:
        assert exc.code == "invalid_category"
    else:  # pragma: no cover
        raise AssertionError("应抛出 invalid_category")


def test_migrate_v1_db_backfills_category(tmp_path: Path):
    path = tmp_path / "v1.db"
    db = Database(path)
    ts = "2026-12-26T09:00:00+08:00"
    with db.write() as conn:
        conn.execute(
            "INSERT INTO mainlines(id, name, description, color, owner, sort_order, archived, created_at, updated_at) VALUES('ML','ml','','#000','W1',0,0,?,?)",
            (ts, ts),
        )
        conn.execute(
            "INSERT INTO milestones(id, mainline_id, name, description, sort_order, created_at, updated_at) VALUES('MS','ML','ms','',0,?,?)",
            (ts, ts),
        )
        rows = [("M4-01", "meta"), ("M1-03", "tool"), ("M2-04", "tool"), ("W2-REV-M1-01", "meta"), ("V2-TASK-HUB", "tool"), ("ZZZ-1", "meta")]
        for tid, cat in rows:
            conn.execute(
                "INSERT INTO tasks(id, milestone_id, title, status, category, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                (tid, "MS", f"task {tid}", "done", cat, ts, ts),
            )

    # 降级为 v1：去掉 category 列与索引，schema_version 回退
    raw = sqlite3.connect(path)
    raw.execute("DROP INDEX IF EXISTS idx_tasks_category")
    raw.execute("ALTER TABLE tasks DROP COLUMN category")
    raw.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', '1')")
    raw.commit()
    cols = {r[1] for r in raw.execute("PRAGMA table_info(tasks)").fetchall()}
    assert "category" not in cols
    raw.close()

    # 重新打开：DDL 不应因缺列报错，迁移自动补列并按编号回填
    db2 = Database(path)
    with db2.read() as conn:
        got = {r["id"]: r["category"] for r in conn.execute("SELECT id, category FROM tasks").fetchall()}
        ver = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()["value"]
        idx = conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='idx_tasks_category'").fetchone()
    assert ver == str(SCHEMA_VERSION)
    assert idx is not None
    assert got == {"M4-01": "meta", "M1-03": "tool", "M2-04": "tool", "W2-REV-M1-01": "meta", "V2-TASK-HUB": "tool", "ZZZ-1": "meta"}

    # 再打开一次（已是 v2）应幂等，不重置已有类别
    with db2.write() as conn:
        conn.execute("UPDATE tasks SET category='project' WHERE id='ZZZ-1'")
    Database(path)
    with Database(path).read() as conn:
        assert conn.execute("SELECT category FROM tasks WHERE id='ZZZ-1'").fetchone()["category"] == "project"


def test_importer_assigns_category(tmp_path: Path):
    root = tmp_path / "v2"
    (root / "_runtime" / "plan").mkdir(parents=True)
    export = {
        "exported_at": "2026-12-26T09:00:00+08:00",
        "tasks": [
            {"id": 1, "key": "M4-01", "title": "核验", "status": "done", "priority": 1, "created_at": "2026-12-20T08:00:00+08:00", "updated_at": "2026-12-21T08:00:00+08:00"},
            {"id": 2, "key": "M1-03", "title": "网关", "status": "done", "priority": 1, "created_at": "2026-12-20T08:00:00+08:00", "updated_at": "2026-12-21T08:00:00+08:00"},
            {"id": 3, "key": "V2-TASK-HUB", "title": "任务中枢", "status": "done", "priority": 1, "created_at": "2026-12-20T08:00:00+08:00", "updated_at": "2026-12-21T08:00:00+08:00"},
        ],
        "events": [],
    }
    (root / "_runtime" / "plan" / "tasks_export.json").write_text(json.dumps(export, ensure_ascii=False), encoding="utf-8")
    db_path = tmp_path / "import.db"
    result = I.import_v2(root, db_path, reset=True)
    assert result["ok"] and result["stats"]["tasks"] == 3
    with Database(db_path).read() as conn:
        got = {r["id"]: r["category"] for r in conn.execute("SELECT id, category FROM tasks").fetchall()}
    assert got == {"M4-01": "meta", "M1-03": "tool", "V2-TASK-HUB": "tool"}
