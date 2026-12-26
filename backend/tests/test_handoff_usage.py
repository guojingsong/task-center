"""A5 / P-60：控制权转移（task.handed_off 事件 + 目标可达性告警）；B3 / P-54：任务用量口径。"""
from __future__ import annotations

from conftest import M1, M2, OWNER


def test_handoff_records_event_and_offline_warning(client, task):
    tid = task["id"]
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200

    # 原因必填 / 目标不存在 / 非负责人不能转交 / 转给当前负责人 no_change
    r = client.post(f"/api/v1/tasks/{tid}/handoff", json={"to": "mavis-2", "reason": "  "}, headers=OWNER)
    assert r.status_code == 422 and r.json()["error"] == "reason_required"
    r = client.post(f"/api/v1/tasks/{tid}/handoff", json={"to": "ghost", "reason": "交接"}, headers=OWNER)
    assert r.status_code == 404 and r.json()["error"] == "agent_not_found"
    r = client.post(f"/api/v1/tasks/{tid}/handoff", json={"to": "mavis-2", "reason": "交接"}, headers=M2)
    assert r.status_code == 403 and r.json()["error"] == "forbidden"
    r = client.post(f"/api/v1/tasks/{tid}/handoff", json={"to": "mavis-1", "reason": "交接"}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "no_change"

    # 目标 mavis-2 从未心跳（离线）→ 转移成功但带 warning（不阻止）
    r = client.post(
        f"/api/v1/tasks/{tid}/handoff",
        json={"to": "mavis-2", "reason": "mavis-1 离线，交接给 mavis-2", "note": "从 AC1 继续"},
        headers=OWNER,
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["task"]["assignee"] == "mavis-2"
    assert d["warnings"] == ["target_offline"]
    ev = d["events"][-1]
    assert ev["type"] == "task.handed_off"
    assert ev["data"]["from"] == "mavis-1" and ev["data"]["to"] == "mavis-2"
    assert ev["data"]["by"] == "W1" and ev["data"]["target_online"] is False
    assert "mavis-1 离线" in ev["data"]["reason"] and ev["data"]["note"] == "从 AC1 继续"
    assert "控制权转移" in ev["message"]

    # 目标在线（先心跳）再转交 → 无告警；当前负责人 mavis-2 自己也可转交
    hb = client.post("/api/v1/agents/mavis-3/heartbeat", json={"status": "busy"}, headers={"X-Actor": "mavis-3"})
    assert hb.status_code == 200, hb.text
    r = client.post(f"/api/v1/tasks/{tid}/handoff", json={"to": "mavis-3", "reason": "继续执行"}, headers=M2)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["task"]["assignee"] == "mavis-3" and d["warnings"] == []
    assert d["events"][-1]["data"]["target_online"] is True

    # 终态任务不能转交
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "cancelled", "reason": "测试结束"}, headers=OWNER).status_code == 200
    r = client.post(f"/api/v1/tasks/{tid}/handoff", json={"to": "mavis-2", "reason": "x"}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "terminal_state"


def test_handoff_requires_existing_assignee(client, task_payload):
    payload = {**task_payload, "id": "T-NA1", "title": "未指派任务", "assignee": None, "subtasks": []}
    r = client.post("/api/v1/tasks", json=payload, headers=OWNER)
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/tasks/T-NA1/handoff", json={"to": "mavis-2", "reason": "指派"}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "not_assigned"


def test_usage_optional_unknown_not_zero_and_summary(client, task_payload):
    base = {**task_payload, "subtasks": []}
    r = client.post(
        "/api/v1/tasks",
        json={**base, "id": "T-U1", "title": "用量任务", "usage": {"input_tokens": 1200, "output_tokens": 300, "cached_input_tokens": 200}},
        headers=OWNER,
    )
    assert r.status_code == 201, r.text
    assert r.json()["task"]["usage"] == {"input_tokens": 1200, "output_tokens": 300, "cached_input_tokens": 200}
    # 未上报的任务 usage 为 null（未知），不补 0
    r = client.post("/api/v1/tasks", json={**base, "id": "T-U2", "title": "无用量任务"}, headers=OWNER)
    assert r.status_code == 201 and r.json()["task"]["usage"] is None

    u = client.get("/api/v1/summary").json()["usage"]
    assert u["tasks_total"] == 2 and u["tasks_reported"] == 1 and u["tasks_unknown"] == 1
    assert u["fields"]["input_tokens"] == {"sum": 1200, "reported": 1, "unknown": 0}
    assert u["fields"]["output_tokens"] == {"sum": 300, "reported": 1, "unknown": 0}
    assert u["fields"]["cached_input_tokens"] == {"sum": 200, "reported": 1, "unknown": 0}
    assert u["fields"]["reasoning_output_tokens"] == {"sum": 0, "reported": 0, "unknown": 1}
    # total_tokens 未上报 → 按 input+output 推导一次并标 derived
    assert u["fields"]["total_tokens"] == {"sum": 1500, "reported": 1, "unknown": 0, "derived": 1}

    # 非法 usage 直接拒绝（不钳成 0 混入）
    for bad in ({"input_tokens": -1}, {"bogus": 1}, {"input_tokens": "12"}, {"output_tokens": True}):
        r = client.post("/api/v1/tasks", json={**base, "id": "T-U9", "title": "坏用量", "usage": bad}, headers=OWNER)
        assert r.status_code == 422 and r.json()["error"] == "invalid_usage", (bad, r.text)

    # PATCH 更新 / 显式清空 usage
    r = client.patch("/api/v1/tasks/T-U1", json={"usage": {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500}}, headers=OWNER)
    assert r.status_code == 200, r.text
    assert r.json()["task"]["usage"] == {"input_tokens": 1000, "output_tokens": 500, "total_tokens": 1500}
    r = client.patch("/api/v1/tasks/T-U1", json={"usage": None}, headers=OWNER)
    assert r.status_code == 200 and r.json()["task"]["usage"] is None
    # 取消的任务不进汇总分母
    assert client.post("/api/v1/tasks/T-U2/transition", json={"to": "cancelled", "reason": "不做了"}, headers=OWNER).status_code == 200
    u = client.get("/api/v1/summary").json()["usage"]
    assert u["tasks_total"] == 1 and u["tasks_reported"] == 0 and u["tasks_unknown"] == 1


def test_progress_can_carry_usage(client, task_payload):
    payload = {**task_payload, "id": "T-U3", "title": "进度带用量", "subtasks": [{"title": "唯一验收项"}]}
    assert client.post("/api/v1/tasks", json=payload, headers=OWNER).status_code == 201
    assert client.post("/api/v1/tasks/T-U3/transition", json={"to": "started"}, headers=M1).status_code == 200
    r = client.post("/api/v1/tasks/T-U3/progress", json={"message": "第一段完成", "usage": {"input_tokens": 50, "output_tokens": 20}}, headers=M1)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["task"]["usage"] == {"input_tokens": 50, "output_tokens": 20}
    ev = d["events"][-1]
    assert ev["type"] == "task.progress" and ev["data"]["usage"] == {"input_tokens": 50, "output_tokens": 20}
    # 不发 usage 的进度上报不清空已有用量
    r = client.post("/api/v1/tasks/T-U3/progress", json={"message": "继续"}, headers=M1)
    assert r.status_code == 200 and r.json()["task"]["usage"] == {"input_tokens": 50, "output_tokens": 20}
