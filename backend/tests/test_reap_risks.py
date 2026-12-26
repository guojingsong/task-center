"""A7 / P-04：负责人离线占卡（stale_agent）与超期（overdue）风险只披露；回收需 Owner 显式 reap（幂等、留痕）。"""
from __future__ import annotations

from datetime import datetime, timedelta

from conftest import M1, OWNER


def _set_heartbeat_age(app, agent_id: str, hours: float) -> None:
    old = (datetime.now().astimezone() - timedelta(hours=hours)).isoformat(timespec="seconds")
    with app.state.db.write() as conn:
        conn.execute("UPDATE agents SET last_heartbeat_at=? WHERE id=?", (old, agent_id))


def test_stale_agent_and_overdue_risks_then_explicit_reap(client, task, app):
    tid = task["id"]
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200

    # 负责人心跳在线 → 没有 stale_agent
    assert client.post("/api/v1/agents/mavis-1/heartbeat", json={"status": "busy", "current_task_id": tid}, headers=M1).status_code == 200
    risks = client.get("/api/v1/summary").json()["risks"]
    assert all(r["code"] != "stale_agent" for r in risks)

    # 心跳老化 2 小时（超过 heartbeat_ttl=180s）→ stale_agent，带 reapable 标记
    _set_heartbeat_age(app, "mavis-1", 2)
    risks = client.get("/api/v1/summary").json()["risks"]
    stale = [r for r in risks if r["code"] == "stale_agent"]
    assert len(stale) == 1 and stale[0]["task_id"] == tid and stale[0]["reapable"] is True
    assert stale[0]["level"] == "danger" and "mavis-1" in stale[0]["message"]

    # due_at 已过 5 小时 → overdue（due_source=due_at）
    past = (datetime.now().astimezone() - timedelta(hours=5)).isoformat(timespec="seconds")
    assert client.patch(f"/api/v1/tasks/{tid}", json={"due_at": past}, headers=OWNER).status_code == 200
    risks = client.get("/api/v1/summary").json()["risks"]
    od = [r for r in risks if r["code"] == "overdue" and r["task_id"] == tid]
    assert len(od) == 1 and od[0]["due_source"] == "due_at" and od[0]["age_hours"] >= 4.9

    # 非 owner 不能 reap
    r = client.post(f"/api/v1/tasks/{tid}/reap", json={"reason": "离线占卡"}, headers=M1)
    assert r.status_code == 403 and r.json()["error"] == "forbidden"

    # 负责人仍在线且未 force → 409 assignee_online（不自动回收）
    assert client.post("/api/v1/agents/mavis-1/heartbeat", json={"status": "busy"}, headers=M1).status_code == 200
    r = client.post(f"/api/v1/tasks/{tid}/reap", json={"reason": "占卡过久"}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "assignee_online"

    # 心跳再次老化后正常回收：任务回到 todo、负责人清空、事件 task.reaped 留痕
    _set_heartbeat_age(app, "mavis-1", 2)
    r = client.post(f"/api/v1/tasks/{tid}/reap", json={"reason": "负责人离线，释放占卡"}, headers=OWNER)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["reaped"] is True and d["already"] is False
    t = d["task"]
    assert t["status"] == "todo" and t["assignee"] is None and t["reap_count"] == 1 and t["started_at"] is None
    ev = d["events"][-1]
    assert ev["type"] == "task.reaped"
    assert ev["from_status"] == "started" and ev["to_status"] == "todo"
    assert ev["data"]["from_assignee"] == "mavis-1" and ev["data"]["force"] is False
    assert "负责人离线" in ev["data"]["reason"]

    # 幂等：再次 reap 返回 already=true，不重复写事件
    n_events = len(d["events"])
    r = client.post(f"/api/v1/tasks/{tid}/reap", json={"reason": "重复调用"}, headers=OWNER)
    assert r.status_code == 200, r.text
    d2 = r.json()
    assert d2["reaped"] is False and d2["already"] is True
    assert len(d2["events"]) == n_events and d2["task"]["reap_count"] == 1

    # 释放后不再有 stale_agent 风险
    risks = client.get("/api/v1/summary").json()["risks"]
    assert all(r["code"] != "stale_agent" for r in risks)


def test_reap_rejects_non_occupied_and_allows_force_on_blocked(client, task):
    tid = task["id"]
    # 未开工的任务不可回收
    r = client.post(f"/api/v1/tasks/{tid}/reap", json={}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "not_reapable"

    # 阻塞也算占卡；负责人仍在线时需显式 force
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "blocked", "reason": "等接口"}, headers=M1).status_code == 200
    assert client.post("/api/v1/agents/mavis-1/heartbeat", json={"status": "busy"}, headers=M1).status_code == 200
    r = client.post(f"/api/v1/tasks/{tid}/reap", json={"reason": "阻塞占卡", "force": True}, headers=OWNER)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["task"]["status"] == "todo" and d["task"]["assignee"] is None and d["task"]["blocked_reason"] == ""
    ev = d["events"][-1]
    assert ev["data"]["force"] is True and ev["data"]["from_status"] == "blocked"

    # 未指派的任务不可回收
    r = client.post("/api/v1/tasks", json={"id": "T-NA2", "milestone_id": "MS-T", "title": "未指派", "subtasks": []}, headers=OWNER)
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/tasks/T-NA2/reap", json={}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "not_reapable"
