"""状态机与权限测试：覆盖全部 10 条迁移、角色约束、前置条件与终态保护。"""
from __future__ import annotations

from conftest import M1, M2, OWNER, REVIEWER


def _trans(client, task_id: str, to: str, headers: dict, **extra):
    return client.post(f"/api/v1/tasks/{task_id}/transition", json={"to": to, **extra}, headers=headers)


def _complete_all(client, detail: dict, headers: dict):
    for sub in detail["subtasks"]:
        if sub["status"] != "done":
            r = client.post(f"/api/v1/subtasks/{sub['id']}/complete", json={"evidence": f"demo.py:{sub['sort_order']}"}, headers=headers)
            assert r.status_code == 200, r.text


def test_happy_path_full_lifecycle(client, task):
    tid = task["id"]
    # 1) todo -> started（负责人）
    r = _trans(client, tid, "started", M1, note="开工")
    assert r.status_code == 200, r.text
    d = r.json()
    t = d["task"]
    assert t["status"] == "started" and t["started_at"] and t["last_progress_at"]
    assert t["progress"] == 0
    # 2) 完成全部验收项
    _complete_all(client, d, M1)
    d = client.get(f"/api/v1/tasks/{tid}").json()
    assert d["task"]["progress"] == 100 and d["task"]["subtask_done"] == 2
    # 3) started -> review（负责人）
    r = _trans(client, tid, "review", M1, note="三件套已交，请验收")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["task"]["status"] == "review" and d["task"]["submitted_at"]
    # 4) review -> accepted（验收人）
    r = _trans(client, tid, "accepted", REVIEWER, note="复跑通过")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["task"]["status"] == "accepted" and d["task"]["accepted_at"]
    # 5) accepted -> done（主控，带合入 ref）
    r = _trans(client, tid, "done", OWNER, note="已合入", ref="abc1234")
    assert r.status_code == 200
    d = r.json()
    assert d["task"]["status"] == "done" and d["task"]["done_at"] and d["task"]["progress"] == 100
    # 事件序列
    types = [e["type"] for e in d["events"]]
    assert types.count("task.transitioned") == 4
    verbs = [e["data"].get("verb") for e in d["events"] if e["type"] == "task.transitioned"]
    assert verbs == ["start", "submit", "accept", "merge"]
    assert d["events"][-1]["data"]["ref"] == "abc1234"
    assert d["events"][-1]["from_status"] == "accepted" and d["events"][-1]["to_status"] == "done"


def test_block_and_resume(client, task):
    tid = task["id"]
    assert _trans(client, tid, "started", M1).status_code == 200
    # 缺原因
    r = _trans(client, tid, "blocked", M1)
    assert r.status_code == 422 and r.json()["error"] == "reason_required"
    # 阻塞中不能上报进度
    r = _trans(client, tid, "blocked", M1, reason="等待上游 M2-04 接口")
    assert r.status_code == 200
    d = r.json()
    assert d["task"]["status"] == "blocked" and d["task"]["blocked_reason"] == "等待上游 M2-04 接口"
    r = client.post(f"/api/v1/tasks/{tid}/progress", json={"message": "x"}, headers=M1)
    assert r.status_code == 409 and r.json()["error"] == "invalid_state"
    # 阻塞中允许完成验收项
    sid = d["subtasks"][0]["id"]
    r = client.post(f"/api/v1/subtasks/{sid}/complete", json={"evidence": "a.py:1"}, headers=M1)
    assert r.status_code == 200
    # 恢复
    r = _trans(client, tid, "started", M1, note="阻塞解除")
    assert r.status_code == 200
    t = r.json()["task"]
    assert t["status"] == "started" and t["blocked_reason"] == ""
    assert t["subtask_done"] == 1 and t["progress"] == 50


def test_reject_and_rework(client, task):
    tid = task["id"]
    assert _trans(client, tid, "started", M1).status_code == 200
    d = client.get(f"/api/v1/tasks/{tid}").json()
    _complete_all(client, d, M1)
    assert _trans(client, tid, "review", M1, note="请验收").status_code == 200
    # 退回必须写原因
    r = _trans(client, tid, "rejected", REVIEWER)
    assert r.status_code == 422 and r.json()["error"] == "reason_required"
    r = _trans(client, tid, "rejected", REVIEWER, reason="证据缺 file:line")
    assert r.status_code == 200
    t = r.json()["task"]
    assert t["status"] == "rejected" and t["reject_reason"] == "证据缺 file:line"
    # rejected 下不能直接提交验收
    r = _trans(client, tid, "review", M1)
    assert r.status_code == 409 and r.json()["error"] == "invalid_transition"
    # 返工
    r = _trans(client, tid, "started", M1, note="补证据")
    assert r.status_code == 200
    t = r.json()["task"]
    assert t["status"] == "started" and t["reject_reason"] == ""
    # 退回后重开验收项再提交
    sid = t["children"][0]["id"]
    r = client.post(f"/api/v1/subtasks/{sid}/reopen", json={"note": "补证据"}, headers=M1)
    assert r.status_code == 200
    r = _trans(client, tid, "review", M1)
    assert r.status_code == 409 and r.json()["error"] == "subtasks_incomplete"
    assert r.json()["detail"] == {"done": 1, "total": 2}


def test_submit_requires_all_subtasks(client, task):
    tid = task["id"]
    assert _trans(client, tid, "started", M1).status_code == 200
    r = _trans(client, tid, "review", M1)
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "subtasks_incomplete" and body["detail"] == {"done": 0, "total": 2}
    # 主控也不能绕过验收项门禁
    assert _trans(client, tid, "review", OWNER).status_code == 409


def test_invalid_transitions_and_terminal_state(client, task):
    tid = task["id"]
    r = _trans(client, tid, "accepted", OWNER)
    assert r.status_code == 409 and r.json()["error"] == "invalid_transition"
    r = _trans(client, tid, "blocked", OWNER, reason="x")
    assert r.status_code == 409 and r.json()["error"] == "invalid_transition"  # 待开始的任务不能直接阻塞
    r = _trans(client, tid, "review", OWNER)
    assert r.status_code == 409
    r = _trans(client, tid, "unknown", OWNER)
    assert r.status_code == 422 and r.json()["error"] == "invalid_status"


def test_role_permissions(client, task):
    tid = task["id"]
    # 非负责人不能开始
    r = _trans(client, tid, "started", M2)
    assert r.status_code == 403 and r.json()["error"] == "forbidden"
    # 验收人不能开始
    r = _trans(client, tid, "started", REVIEWER)
    assert r.status_code == 403
    assert _trans(client, tid, "started", M1).status_code == 200
    d = client.get(f"/api/v1/tasks/{tid}").json()
    _complete_all(client, d, M1)
    # 负责人不能自验收
    assert _trans(client, tid, "review", M1).status_code == 200
    r = _trans(client, tid, "accepted", M1)
    assert r.status_code == 403 and r.json()["error"] == "forbidden"
    # 验收人不能代提交（review 状态没有 → started 的结构迁移，先判结构 409）
    assert _trans(client, tid, "started", REVIEWER).status_code == 409
    assert _trans(client, tid, "cancelled", REVIEWER, reason="x").status_code == 403
    # 执行体不能取消
    assert _trans(client, tid, "cancelled", M1, reason="x").status_code == 403
    # 验收人通过
    assert _trans(client, tid, "accepted", REVIEWER).status_code == 200
    # accepted 重新打开仅主控（owner）
    assert _trans(client, tid, "started", REVIEWER).status_code == 403
    assert _trans(client, tid, "started", OWNER, note="发现缺项，重开").status_code == 200
    # 主控可代验收
    d = client.get(f"/api/v1/tasks/{tid}").json()
    _complete_all(client, d, M1)
    assert _trans(client, tid, "review", OWNER).status_code == 200
    assert _trans(client, tid, "accepted", OWNER).status_code == 200
    assert _trans(client, tid, "done", OWNER).status_code == 200
    # 终态保护
    r = _trans(client, tid, "started", OWNER)
    assert r.status_code == 409 and r.json()["error"] == "terminal_state"


def test_cancel_requires_reason_and_is_terminal(client, task):
    tid = task["id"]
    assert _trans(client, tid, "started", M1).status_code == 200
    r = _trans(client, tid, "cancelled", OWNER)
    assert r.status_code == 422 and r.json()["error"] == "reason_required"
    r = _trans(client, tid, "cancelled", OWNER, reason="需求取消")
    assert r.status_code == 200 and r.json()["task"]["status"] == "cancelled"
    assert _trans(client, tid, "started", OWNER).status_code == 409
    assert r.json()["task"]["done_at"] is None


def test_actor_required_and_unknown(client, task):
    tid = task["id"]
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"})
    assert r.status_code == 400 and r.json()["error"] == "actor_required"
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers={"X-Actor": "ghost"})
    assert r.status_code == 403 and r.json()["error"] == "unknown_actor"
    # body.actor 等价于 X-Actor
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started", "actor": "mavis-1"})
    assert r.status_code == 200
