"""导入器测试：合成 V2 快照结构 + 真实快照（存在时）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from taskcenter.db import Database
from taskcenter.importer import extract_criteria, import_v2


def _make_fake_v2(root: Path) -> None:
    plan = root / "_runtime" / "plan"
    plan.mkdir(parents=True)
    deliveries = root / "_runtime" / "deliveries"
    (root / "_runtime" / "dispatch").mkdir(parents=True)
    (root / "_runtime" / "dispatch" / "M1-03.md").write_text("# M1-03", encoding="utf-8")

    export = {
        "exported_at": "2026-12-26 10:00:00",
        "tasks": [
            {"id": 1, "key": "M1-03", "title": "M1-03 网关装配", "spec": "spec A", "status": "review", "owner": "mavis-1", "priority": 1, "created_at": "2026-12-24 19:58:00", "updated_at": "2026-12-26 07:55:00"},
            {"id": 2, "key": "M2-04", "title": "M2-04 观测收口", "spec": "spec B", "status": "started", "owner": "mavis-2", "priority": 1, "created_at": "2026-12-26 07:56:00", "updated_at": "2026-12-26 07:56:00"},
            {"id": 3, "key": "M4-01", "title": "M4 核验", "spec": "", "status": "started", "owner": "mavis-4", "priority": 2, "created_at": "2026-12-24 19:58:00", "updated_at": "2026-12-26 07:56:00"},
            {"id": 4, "key": "W2-REV-M1-01", "title": "W2 复核", "spec": "", "status": "done", "owner": "W2", "priority": 1, "created_at": "2026-12-24 21:21:00", "updated_at": "2026-12-26 07:55:00"},
            {"id": 5, "key": "W3-ACCEPT-01", "title": "W3 复核", "spec": "", "status": "cancelled", "owner": "W3", "priority": 1, "created_at": "2026-12-24 19:58:00", "updated_at": "2026-12-24 21:22:00"},
            {"id": 6, "key": "V2-TASK-HUB", "title": "任务中枢", "spec": "", "status": "done", "owner": "W1", "priority": 1, "created_at": "2026-12-24 19:58:00", "updated_at": "2026-12-26 07:56:00"},
        ],
        "events": [
            {"id": 1, "task_id": 1, "ts": "2026-12-26 07:55:00", "actor": "W1", "kind": "status_change", "body": "状态 started -> review：交付齐", "meta": {"from": "started", "to": "review"}},
            {"id": 2, "task_id": 1, "ts": "2026-12-24 19:58:00", "actor": "W1", "kind": "created", "body": "mavis-1 开工", "meta": {"status": "started"}},
            {"id": 3, "task_id": 4, "ts": "2026-12-25 08:40:00", "actor": "W2", "kind": "comment", "body": "复核通过", "meta": {}},
        ],
        "agents": [],
    }
    (plan / "tasks_export.json").write_text(json.dumps(export, ensure_ascii=False), encoding="utf-8")
    roster = {"roles": [{"id": "M4", "machine": "移动云电脑（Z:）", "scheduler": "marvis", "pending": True}, {"id": "W1", "machine": "本机 TTT002（L:）", "scheduler": "workbuddy"}]}
    (plan / "roster.json").write_text(json.dumps(roster, ensure_ascii=False), encoding="utf-8")

    # M1-03: 证据齐（两种 criteria 结构），有 STARTED
    d1 = deliveries / "M1-03"
    d1.mkdir(parents=True)
    (d1 / "STARTED").write_text("TTT002 2026-12-25 10:00", encoding="utf-8")
    (d1 / "report.md").write_text("# report", encoding="utf-8")
    (d1 / "DONE").write_text("done", encoding="utf-8")
    evidence1 = {
        "batch": "M1-03",
        "criteria": [
            {"id": "C1", "requirement": "三变量识别与解析口径", "impl": "assembly.py:54 MAX_MODELS=64", "status": "covered", "tests": ["test_env_a", "test_env_b"]},
            {"requirement": "失败路径 fail-fast", "impl": "assembly.py:88", "status": "partial"},
            {"criterion": "纯字符串判据也要兼容"},
        ],
    }
    (d1 / "evidence.json").write_text(json.dumps(evidence1, ensure_ascii=False), encoding="utf-8")

    # M2-04: 只有 STARTED + report（无 evidence）
    d2 = deliveries / "M2-04"
    d2.mkdir(parents=True)
    (d2 / "STARTED").write_text("TTT002 2026-12-26 07:10", encoding="utf-8")
    (d2 / "report.md").write_text("# report", encoding="utf-8")

    # M4-01: 只有 STARTED，长期无产物
    d3 = deliveries / "M4-01"
    d3.mkdir(parents=True)
    (d3 / "STARTED").write_text("PC 2026-12-23 09:39", encoding="utf-8")


def test_extract_criteria_tolerant_shapes():
    crit = extract_criteria(
        {
            "criteria": [
                {"id": "T1-1", "task": "P-15 超时接口不设默认值", "criterion": "无默认秒数", "status": "covered", "impl": "approval_timeout.py:284", "test": "test_no_default"},
                {"item": "默认只读行为不变", "impl": "export.py:190-191", "tests": ["test_a", "test_b"]},
                {"statement": "不认识的字段名应跳过"},
                "纯字符串判据",
                {"text": "明确未完成项", "status": "open"},
            ]
        }
    )
    titles = [c["title"] for c in crit]
    assert "P-15 超时接口不设默认值" in titles
    assert "默认只读行为不变" in titles
    assert "纯字符串判据" in titles
    by_title = {c["title"]: c for c in crit}
    assert by_title["默认只读行为不变"]["status"] == "done"  # 无 status 视为执行体已声明
    assert "export.py:190-191" in by_title["默认只读行为不变"]["evidence"]
    assert by_title["明确未完成项"]["status"] == "todo"
    assert len(crit) == 4  # 未知字段项被跳过


def test_import_fake_snapshot(tmp_path):
    root = tmp_path / "v2"
    _make_fake_v2(root)
    db_path = tmp_path / "import.db"
    result = import_v2(root, db_path, reset=True)
    st = result["stats"]
    assert result["ok"] is True
    assert st["mainlines"] == 3 and st["milestones"] == 5 and st["tasks"] == 6
    assert st["subtasks"] == 3 and st["subtasks_done"] == 2

    db = Database(db_path)
    with db.read() as conn:
        tasks = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM tasks").fetchall()}
        assert tasks["M1-03"]["status"] == "review" and tasks["M1-03"]["progress"] == 100
        assert tasks["M1-03"]["reviewer"] == "W2" and tasks["M1-03"]["assignee"] == "mavis-1"
        assert tasks["M1-03"]["started_at"] is not None
        assert tasks["M2-04"]["progress"] == 80 and tasks["M2-04"]["reviewer"] == "W2"
        assert tasks["M4-01"]["progress"] == 10 and tasks["M4-01"]["milestone_id"] == "MS-VERIFY"
        assert tasks["W2-REV-M1-01"]["milestone_id"] == "MS-W2" and tasks["W2-REV-M1-01"]["reviewer"] == "W1"
        assert tasks["V2-TASK-HUB"]["milestone_id"] == "MS-HUB-V4"
        assert tasks["W3-ACCEPT-01"]["status"] == "cancelled" and tasks["W3-ACCEPT-01"]["progress"] == 0
        subs = [dict(r) for r in conn.execute("SELECT * FROM subtasks WHERE task_id='M1-03' ORDER BY id").fetchall()]
        assert [s["id"] for s in subs] == ["M1-03.AC1", "M1-03.AC2", "M1-03.AC3"]
        assert [s["status"] for s in subs] == ["done", "todo", "done"]
        ev_types = [r["type"] for r in conn.execute("SELECT type FROM events WHERE task_id='M1-03' ORDER BY seq").fetchall()]
        assert ev_types.count("task.created") == 1  # 历史 created 去重
        assert "task.transitioned" in ev_types
        # roster 的 pending 写入 note
        note = conn.execute("SELECT note FROM agents WHERE id='mavis-4'").fetchone()["note"]
        assert "pending" in note
        # 导入来源元数据
        assert conn.execute("SELECT value FROM meta WHERE key='v2_import_at'").fetchone() is not None

    # 通过服务层读取树：四级结构与容器统计
    from taskcenter import service as S
    from taskcenter.config import Settings

    tree = S.get_tree(db)
    assert [m["id"] for m in tree["mainlines"]] == ["ML-EXEC", "ML-REV", "ML-HUB"]
    exec_ml = tree["mainlines"][0]
    assert exec_ml["stats"]["total"] == 3 and exec_ml["stats"]["counts"]["review"] == 1 and exec_ml["stats"]["counts"]["started"] == 2
    assert exec_ml["stats"]["counts"]["todo"] == 0
    ms_verify = next(m for m in exec_ml["children"] if m["id"] == "MS-VERIFY")
    assert ms_verify["children"][0]["id"] == "M4-01"
    summary = S.summary(db, Settings.from_env())
    assert summary["totals"]["tasks"] == 6 and summary["totals"]["subtasks"] == 3


def test_real_v2_snapshot_if_present(tmp_path):
    real_root = Path(__file__).resolve().parents[4]
    if not (real_root / "_runtime" / "plan" / "tasks_export.json").is_file():
        pytest.skip("未找到真实 V2 快照")
    db_path = tmp_path / "real-import.db"
    result = import_v2(real_root, db_path, reset=True)
    st = result["stats"]
    assert st["tasks"] >= 10 and st["mainlines"] == 3 and st["milestones"] == 5
    assert st["subtasks"] >= 10
    db = Database(db_path)
    with db.read() as conn:
        keys = {r["id"] for r in conn.execute("SELECT id FROM tasks").fetchall()}
        assert "M3-03" in keys and "M2-04" in keys and "V2-TASK-HUB" in keys
        row = conn.execute("SELECT status, reviewer FROM tasks WHERE id='M3-03'").fetchone()
        assert row["status"] == "done" and row["reviewer"] == "W2"
