"""REST 接口测试：分级结构、任务 CRUD、验收项、进度、事件、执行体、令牌鉴权。"""
from __future__ import annotations

from conftest import M1, M2, OWNER, REVIEWER


def test_health_and_meta(client):
    h = client.get("/api/v1/health").json()
    assert h["ok"] is True and h["service"] == "v2-task-center"
    meta = client.get("/api/v1/meta").json()
    assert [s["value"] for s in meta["statuses"]] == ["todo", "started", "blocked", "review", "accepted", "rejected", "done", "cancelled"]
    assert len(meta["transitions"]) == 10
    assert {p["value"] for p in meta["priorities"]} == {"P0", "P1", "P2", "P3"}
    assert meta["auth_required"] is False


def test_create_mainline_milestone_and_tree(client, task_payload):
    r = client.post("/api/v1/mainlines", json={"name": "新主线", "description": "自动编号"}, headers=OWNER)
    assert r.status_code == 201, r.text
    ml = r.json()
    assert ml["id"] == "ML-01" and ml["children"] == [] and ml["progress"] == 0

    r = client.post("/api/v1/milestones", json={"mainline_id": "ML-01", "name": "阶段一"}, headers=OWNER)
    assert r.status_code == 201
    ms = r.json()
    assert ms["id"] == "MS-01" and ms["mainline_id"] == "ML-01"

    payload = {**task_payload, "id": "M9-01", "milestone_id": "MS-01"}
    r = client.post("/api/v1/tasks", json=payload, headers=OWNER)
    assert r.status_code == 201, r.text
    t = r.json()["task"]
    assert t["status"] == "todo" and t["subtask_total"] == 2 and t["progress"] == 0
    assert [s["id"] for s in t["children"]] == ["M9-01.AC1", "M9-01.AC2"]

    tree = client.get("/api/v1/tree").json()
    assert tree["seq"] >= 1
    ml_node = next(m for m in tree["mainlines"] if m["id"] == "ML-01")
    assert ml_node["stats"]["total"] == 1 and ml_node["stats"]["counts"]["todo"] == 1
    assert ml_node["children"][0]["children"][0]["uid"] == "task:M9-01"
    assert ml_node["children"][0]["children"][0]["children"][0]["type"] == "subtask"
    # 筛选：status 不匹配则整条主线被裁掉
    assert client.get("/api/v1/tree?status=started").json()["mainlines"] == []
    assert client.get("/api/v1/tree?q=M9-01").json()["mainlines"][0]["id"] == "ML-01"
    # 平铺列表
    items = client.get("/api/v1/tasks?mainline=ML-01").json()
    assert items["total"] == 1 and items["items"][0]["milestone_name"] == "阶段一"


def test_create_permissions_and_validation(client, task_payload):
    r = client.post("/api/v1/mainlines", json={"name": "x"}, headers=M1)
    assert r.status_code == 403 and r.json()["error"] == "forbidden"
    r = client.post("/api/v1/milestones", json={"mainline_id": "ML-T", "name": "x"}, headers=REVIEWER)
    assert r.status_code == 403
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "X-1"}, headers=M1)
    assert r.status_code == 403
    # 缺 actor
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "X-1"})
    assert r.status_code == 400 and r.json()["error"] == "actor_required"
    # 重复编号
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "T-100"}, headers=OWNER)
    assert r.status_code == 201
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "T-100"}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "duplicate_id"
    # 不存在的里程碑 / 执行体 / 依赖
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "X-2", "milestone_id": "MS-NOPE"}, headers=OWNER)
    assert r.status_code == 404
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "X-2", "assignee": "nobody"}, headers=OWNER)
    assert r.status_code == 422 and r.json()["error"] == "unknown_agent"
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "X-2", "depends_on": ["NOPE"]}, headers=OWNER)
    assert r.status_code == 404
    # 非法优先级 / 空标题 / 非法 SLA
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "X-3", "priority": "P9"}, headers=OWNER)
    assert r.status_code == 422 and r.json()["error"] == "invalid_priority"
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "X-3", "title": "  "}, headers=OWNER)
    assert r.status_code == 422
    r = client.post("/api/v1/tasks", json={**task_payload, "id": "X-3", "sla_hours": -1}, headers=OWNER)
    assert r.status_code == 422


def test_auto_task_id_and_defaults(client):
    r = client.post("/api/v1/tasks", json={"milestone_id": "MS-T", "title": "自动编号任务"}, headers=OWNER)
    assert r.status_code == 201
    t = r.json()["task"]
    assert t["id"] == "T-001" and t["priority"] == "P2" and t["status"] == "todo" and t["assignee"] is None


def test_patch_task_and_dependency_cycle(client, task, task_payload):
    assert client.post("/api/v1/tasks", json={**task_payload, "id": "T-101"}, headers=OWNER).status_code == 201
    r = client.patch("/api/v1/tasks/T-100", json={"title": "新标题", "assignee": "mavis-2", "priority": "P0", "depends_on": ["T-101"]}, headers=M1)
    assert r.status_code == 403
    r = client.patch("/api/v1/tasks/T-100", json={"title": "新标题", "assignee": "mavis-2", "priority": "P0", "depends_on": ["T-101"]}, headers=OWNER)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["task"]["title"] == "新标题" and d["task"]["assignee"] == "mavis-2" and d["task"]["priority"] == "P0"
    assert d["task"]["depends_on"] == ["T-101"]
    assert d["depends_on"][0]["id"] == "T-101"
    # 反向依赖形成环
    r = client.patch("/api/v1/tasks/T-101", json={"depends_on": ["T-100"]}, headers=OWNER)
    assert r.status_code == 422 and r.json()["error"] == "dependency_cycle"
    # 无变化
    r = client.patch("/api/v1/tasks/T-100", json={"title": "新标题"}, headers=OWNER)
    assert r.status_code == 422 and r.json()["error"] == "empty_update"
    # 清空负责人用 null
    r = client.patch("/api/v1/tasks/T-100", json={"assignee": None}, headers=OWNER)
    assert r.status_code == 200 and r.json()["task"]["assignee"] is None


def test_progress_manual_task(client, task_payload):
    payload = {**task_payload, "id": "T-200", "subtasks": []}
    assert client.post("/api/v1/tasks", json=payload, headers=OWNER).status_code == 201
    # todo 状态不能上报
    r = client.post("/api/v1/tasks/T-200/progress", json={"percent": 10}, headers=M1)
    assert r.status_code == 409 and r.json()["error"] == "invalid_state"
    assert client.post("/api/v1/tasks/T-200/transition", json={"to": "started"}, headers=M1).status_code == 200
    # 缺 percent
    r = client.post("/api/v1/tasks/T-200/progress", json={"message": "无百分比"}, headers=M1)
    assert r.status_code == 422 and r.json()["error"] == "percent_required"
    # 越界由 schema 拦截
    r = client.post("/api/v1/tasks/T-200/progress", json={"percent": 120}, headers=M1)
    assert r.status_code == 422 and r.json()["error"] == "validation_error"
    # 非负责人
    r = client.post("/api/v1/tasks/T-200/progress", json={"percent": 10}, headers=M2)
    assert r.status_code == 403
    r = client.post("/api/v1/tasks/T-200/progress", json={"percent": 35, "message": "接口已完成"}, headers=M1)
    assert r.status_code == 200, r.text
    t = r.json()["task"]
    assert t["progress"] == 35
    assert r.json()["events"][-1]["type"] == "task.progress"


def test_subtasks_managed_progress_and_evidence(client, task):
    tid = task["id"]
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200
    # 有验收项时手工 percent 被拒绝
    r = client.post(f"/api/v1/tasks/{tid}/progress", json={"percent": 50}, headers=M1)
    assert r.status_code == 409 and r.json()["error"] == "progress_managed_by_subtasks"
    # 无 percent 的进度上报返回当前完成比例
    r = client.post(f"/api/v1/tasks/{tid}/progress", json={"message": "正在写测试"}, headers=M1)
    assert r.status_code == 200 and r.json()["task"]["progress"] == 0
    sid1, sid2 = f"{tid}.AC1", f"{tid}.AC2"
    # 其他执行体不能勾选
    r = client.post(f"/api/v1/subtasks/{sid1}/complete", json={"evidence": "x.py:1"}, headers=M2)
    assert r.status_code == 403
    # 验收人也不能勾选执行体的验收项
    r = client.post(f"/api/v1/subtasks/{sid1}/complete", json={"evidence": "x.py:1"}, headers=REVIEWER)
    assert r.status_code == 403
    r = client.post(f"/api/v1/subtasks/{sid1}/complete", json={"evidence": "assembly.py:54"}, headers=M1)
    assert r.status_code == 200, r.text
    d = r.json()
    sub = next(s for s in d["subtasks"] if s["id"] == sid1)
    assert sub["done"] is True and sub["evidence"] == "assembly.py:54" and sub["done_by"] == "mavis-1"
    assert d["task"]["progress"] == 50 and d["task"]["subtask_done"] == 1
    # 重复完成
    r = client.post(f"/api/v1/subtasks/{sid1}/complete", json={}, headers=M1)
    assert r.status_code == 409 and r.json()["error"] == "no_change"
    # 新增验收项：AC3
    r = client.post(f"/api/v1/tasks/{tid}/subtasks", json={"title": "补充文档"}, headers=M1)
    assert r.status_code == 201, r.text
    d = r.json()
    assert [s["id"] for s in d["subtasks"]] == [sid1, sid2, f"{tid}.AC3"]
    assert d["task"]["progress"] == 33  # 1/3
    # 重开 AC1
    r = client.post(f"/api/v1/subtasks/{sid1}/reopen", json={"note": "证据不足"}, headers=M1)
    assert r.status_code == 200
    d = r.json()
    assert d["task"]["subtask_done"] == 0 and d["task"]["progress"] == 0
    # 删除 AC3
    r = client.delete(f"/api/v1/subtasks/{tid}.AC3", headers=M1)
    assert r.status_code == 200
    assert len(r.json()["subtasks"]) == 2
    # 提交后不允许增删验收项
    # 提交前每项已完成的验收项都必须带证据（A3 / P-77 证据门）
    for s in client.get(f"/api/v1/tasks/{tid}").json()["subtasks"]:
        assert client.post(f"/api/v1/subtasks/{s['id']}/complete", json={"evidence": f"{s['id']}: demo"}, headers=M1).status_code == 200
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "review"}, headers=M1).status_code == 200
    r = client.post(f"/api/v1/tasks/{tid}/subtasks", json={"title": "太晚了"}, headers=M1)
    assert r.status_code == 409
    r = client.delete(f"/api/v1/subtasks/{tid}.AC1", headers=OWNER)
    assert r.status_code == 409


def test_comments_events_and_incremental_polling(client, task):
    tid = task["id"]
    r = client.post(f"/api/v1/tasks/{tid}/comment", json={"message": "请优先处理"}, headers=REVIEWER)
    assert r.status_code == 200
    assert r.json()["events"][-1]["type"] == "task.comment"
    r = client.post(f"/api/v1/tasks/{tid}/comment", json={"message": "  "}, headers=REVIEWER)
    assert r.status_code == 422 and r.json()["error"] == "empty_comment"
    before = client.get("/api/v1/events").json()
    seq0 = before["seq"]
    assert seq0 >= 2
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200
    after = client.get(f"/api/v1/events?after_seq={seq0}").json()
    assert after["count"] == 1
    ev = after["events"][0]
    assert ev["type"] == "task.transitioned" and ev["to_status"] == "started" and ev["task_id"] == tid and ev["actor"] == "mavis-1"
    assert after["seq"] == seq0 + 1
    # 按任务过滤
    evs = client.get(f"/api/v1/events?task_id={tid}").json()["events"]
    assert {e["type"] for e in evs} >= {"task.created", "task.comment", "task.transitioned"}
    # 不存在任务
    assert client.get("/api/v1/tasks/NOPE").status_code == 404
    assert client.get("/api/v1/tasks/NOPE/events").status_code == 404


def test_agents_heartbeat_and_work_inbox(client, task):
    agents = client.get("/api/v1/agents").json()
    ids = {a["id"] for a in agents["items"]}
    assert {"W1", "owner", "W2", "W3", "mavis-1", "mavis-6"} <= ids
    # 夹具里 W1 建过主线，因此 W1 已有心跳；其余执行体尚未心跳，均离线
    by_id = {a["id"]: a for a in agents["items"]}
    assert by_id["mavis-1"]["online"] is False and by_id["W2"]["online"] is False
    assert by_id["W1"]["online"] is True and agents["online"] == 1
    # 心跳：本人
    r = client.post("/api/v1/agents/mavis-1/heartbeat", json={"status": "busy", "current_task_id": "T-100", "note": "处理中"}, headers=M1)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["online"] is True and a["status"] == "busy" and a["current_task_id"] == "T-100"
    assert client.get("/api/v1/agents").json()["online"] == 2
    # 代替他人心跳：禁止；主控可以
    r = client.post("/api/v1/agents/mavis-1/heartbeat", json={"status": "idle"}, headers=M2)
    assert r.status_code == 403
    r = client.post("/api/v1/agents/mavis-2/heartbeat", json={"status": "idle"}, headers=OWNER)
    assert r.status_code == 200
    r = client.post("/api/v1/agents/mavis-1/heartbeat", json={"status": "weird"}, headers=M1)
    assert r.status_code == 422 and r.json()["error"] == "invalid_agent_status"
    r = client.post("/api/v1/agents/mavis-1/heartbeat", json={"current_task_id": "NOPE"}, headers=M1)
    assert r.status_code == 404
    r = client.post("/api/v1/agents/ghost/heartbeat", json={}, headers=OWNER)
    assert r.status_code == 404
    # 事件带 agent.heartbeat
    evs = client.get("/api/v1/events?limit=50").json()["events"]
    assert any(e["type"] == "agent.heartbeat" and e["entity_id"] == "mavis-1" for e in evs)
    # 工作总结：ready 包含待开始任务
    work = client.get("/api/v1/agents/mavis-1/work").json()
    assert [w["task"]["id"] for w in work["ready"]] == ["T-100"]
    assert work["current"] == [] and work["waiting"] == []
    # 依赖未满足时进入 waiting
    r = client.post("/api/v1/tasks", json={"milestone_id": "MS-T", "title": "后续任务", "assignee": "mavis-1", "depends_on": ["T-100"]}, headers=OWNER)
    assert r.status_code == 201
    follow_id = r.json()["task"]["id"]
    work = client.get("/api/v1/agents/mavis-1/work").json()
    assert [w["task"]["id"] for w in work["waiting"]] == [follow_id]
    assert work["waiting"][0]["task"]["unresolved_deps"] == ["T-100"]


def test_summary_risks_blocked_and_stale(client, task, app):
    tid = task["id"]
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200
    # 把 last_progress_at 拨到 10 小时前，触发 stale 风险
    with app.state.db.write() as conn:
        conn.execute("UPDATE tasks SET last_progress_at='2026-01-01T00:00:00+08:00' WHERE id=?", (tid,))
    s = client.get("/api/v1/summary").json()
    assert s["totals"]["tasks"] == 1 and s["by_status"]["started"] == 1 and s["wip"] == 1
    assert s["agents"]["total"] == 10
    codes = {r["code"] for r in s["risks"]}
    assert "stale" in codes
    # 阻塞风险
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "blocked", "reason": "等接口"}, headers=M1)
    assert r.status_code == 200
    s = client.get("/api/v1/summary").json()
    blocked = [r for r in s["risks"] if r["code"] == "blocked"]
    assert blocked and blocked[0]["task_id"] == tid and blocked[0]["message"] == "等接口"


def test_token_auth(tmp_path):
    from fastapi.testclient import TestClient

    from taskcenter.app import create_app
    from taskcenter.config import Settings

    app = create_app(Settings(db_path=str(tmp_path / "auth.db"), token="s3cret", web_dist=str(tmp_path / "nodist")))
    c = TestClient(app)
    assert c.get("/api/v1/health").status_code == 200
    r = c.get("/api/v1/meta")
    assert r.status_code == 401 and r.json()["error"] == "unauthorized"
    assert c.get("/api/v1/meta", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/v1/meta", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.get("/api/v1/meta?token=s3cret").status_code == 200
    assert c.get("/api/v1/tree", headers={"X-Hub-Token": "s3cret"}).status_code == 200


def test_unknown_api_route_returns_json(client):
    r = client.get("/api/v1/nope")
    assert r.status_code == 404
    assert r.json()["error"] == "not_found"
