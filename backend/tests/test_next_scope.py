"""P-37：确定性「下一任务」（/next）与写范围冲突门（scope_conflict）。"""
from __future__ import annotations

from conftest import OWNER, M1, M2


def _mk(client, payload: dict, task_id: str, **over):
    body = {**payload, "id": task_id, "subtasks": [], **over}
    resp = client.post("/api/v1/tasks", json=body, headers=OWNER)
    assert resp.status_code == 201, resp.text
    return resp.json()["task"]


def test_next_requires_registered_agent(client):
    resp = client.get("/api/v1/next?agent=nobody")
    assert resp.status_code == 404
    assert resp.json()["error"] == "agent_not_found"


def test_next_deterministic_order_and_work_integration(client, task_payload):
    # 编号刻意制造逆序：确定性排序必须忽略创建顺序
    _mk(client, task_payload, "N-05", priority="P2", assignee="mavis-1")
    _mk(client, task_payload, "N-02", priority="P1", assignee="mavis-1")
    _mk(client, task_payload, "N-07", priority="P1", assignee="mavis-1")  # 与 N-02 同优先级同依赖数 → 编号小者先
    _mk(client, task_payload, "N-03", priority="P1", assignee="mavis-1", depends_on=["N-05"])
    _mk(client, task_payload, "N-04", priority="P0", assignee="mavis-2")
    _mk(client, task_payload, "N-01", priority="P0", assignee="mavis-1", depends_on=["N-05"])  # 依赖未完成 → 非候选

    d = client.get("/api/v1/next?agent=mavis-1").json()
    assert d["agent"]["id"] == "mavis-1"
    assert d["next"]["id"] == "N-02"
    assert [c["id"] for c in d["candidates"]] == ["N-02", "N-07", "N-05"]
    assert "优先级" in d["rule"]
    assert d["next"]["depends_on_count"] == 0

    # 不指定 agent：全员候选里取最高优先级（P0 的 N-04）
    all_d = client.get("/api/v1/next").json()
    assert all_d["next"]["id"] == "N-04"

    # 执行体自助取活 work 同时给出 next（与 /next 口径一致）
    work = client.get("/api/v1/agents/mavis-1/work").json()
    assert work["next"]["id"] == "N-02"
    assert "next" in work["hints"]

    # 依赖完成后候选集变化：N-01（P0）解锁且优先级最高 → next 变为 N-01
    assert client.post("/api/v1/tasks/N-05/transition", json={"to": "started"}, headers=M1).status_code == 200
    d_after = client.get("/api/v1/next?agent=mavis-1").json()
    # N-05 现在是 started（不是候选）；N-01 与 N-03 依赖已 done？N-05 只是 started → 仍未完成
    assert [c["id"] for c in d_after["candidates"]] == ["N-02", "N-07"]
    assert client.post("/api/v1/tasks/N-05/transition", json={"to": "review"}, headers=M1).status_code == 200
    assert client.post("/api/v1/tasks/N-05/transition", json={"to": "accepted"}, headers=OWNER).status_code == 200
    assert client.post("/api/v1/tasks/N-05/transition", json={"to": "done"}, headers=OWNER).status_code == 200
    d_final = client.get("/api/v1/next?agent=mavis-1").json()
    assert d_final["next"]["id"] == "N-01"  # P0 且依赖已全部完成


def test_next_order_priority_then_dependency_count(client, task_payload):
    _mk(client, task_payload, "Q-A", priority="P1", assignee="mavis-1")
    _mk(client, task_payload, "Q-B", priority="P1", assignee="mavis-1", depends_on=["Q-A"])
    # Q-A 未完成时 Q-B 不是候选；先把 Q-A 完成，再让 Q-B 可开工
    assert client.post("/api/v1/tasks/Q-A/transition", json={"to": "started"}, headers=M1).status_code == 200
    assert client.post("/api/v1/tasks/Q-A/transition", json={"to": "review"}, headers=M1).status_code == 200
    assert client.post("/api/v1/tasks/Q-A/transition", json={"to": "accepted"}, headers=OWNER).status_code == 200
    assert client.post("/api/v1/tasks/Q-A/transition", json={"to": "done"}, headers=OWNER).status_code == 200
    _mk(client, task_payload, "Q-C", priority="P1", assignee="mavis-1")  # 同优先级，0 依赖
    d = client.get("/api/v1/next?agent=mavis-1").json()
    assert [c["id"] for c in d["candidates"]] == ["Q-C", "Q-B"]
    assert d["next"]["id"] == "Q-C"
    assert d["candidates"][0]["depends_on_count"] == 0
    assert d["candidates"][1]["depends_on_count"] == 1


def test_next_parallel_flag_and_started_scope_conflict(client, app, task_payload):
    _mk(client, task_payload, "S-RUN", priority="P1", assignee="mavis-1", write_scope=["src/api/**"])
    assert client.post("/api/v1/tasks/S-RUN/transition", json={"to": "started"}, headers=M1).status_code == 200

    _mk(client, task_payload, "S-FREE", priority="P1", assignee="mavis-2", write_scope=["docs/**"])
    _mk(client, task_payload, "S-NONE", priority="P1", assignee="mavis-2")

    # 导入通道（source=import）不做创建门校验，可造出与在制任务写范围重叠的待开始任务
    from taskcenter import service as S

    db, broker = app.state.db, app.state.broker
    S.create_task(db, broker, "W1", milestone_id="MS-T", title="导入的重叠任务", id="S-OVL", priority="P1", assignee="mavis-2", write_scope=["SRC/API/v2/router.py"], source="import")

    d = client.get("/api/v1/next?agent=mavis-2").json()
    by_id = {c["id"]: c for c in d["candidates"]}
    assert [c["id"] for c in d["candidates"]] == ["S-FREE", "S-NONE", "S-OVL"]  # 同优先级同依赖数 → 编号序
    assert d["next"]["id"] == "S-FREE"
    assert by_id["S-FREE"]["parallel"] is True and by_id["S-FREE"]["scope_conflicts"] == []
    assert by_id["S-NONE"]["parallel"] is False  # 写范围为空 → 不算并行资格
    assert by_id["S-OVL"]["parallel"] is False
    assert by_id["S-OVL"]["scope_conflicts"][0]["task_id"] == "S-RUN"
    assert by_id["S-OVL"]["scope_conflicts"][0]["overlaps"][0]["theirs"] == "src/api/**"


def test_scope_conflict_gate_on_create_and_update(client, task_payload):
    assert client.post("/api/v1/milestones", json={"id": "MS-T2", "mainline_id": "ML-T", "name": "第二个里程碑"}, headers=OWNER).status_code == 201

    _mk(client, task_payload, "W-A", write_scope=["src/api/**"])
    # 同里程碑、路径被前缀覆盖（大小写与正反斜杠归一）→ 409 scope_conflict
    resp = client.post("/api/v1/tasks", json={**task_payload, "id": "W-B", "subtasks": [], "write_scope": ["SRC\\API\\v2\\x.py"]}, headers=OWNER)
    assert resp.status_code == 409
    err = resp.json()
    assert err["error"] == "scope_conflict"
    assert [c["task_id"] for c in err["detail"]["conflicts"]] == ["W-A"]
    assert err["detail"]["conflicts"][0]["overlaps"][0]["ours"] == "SRC\\API\\v2\\x.py"

    # 路径段前缀不是字符串前缀：src/apis 与 src/api 不重叠
    _mk(client, task_payload, "W-C", write_scope=["src/apis/**"])
    # 不同里程碑同一写范围不冲突
    _mk(client, task_payload, "W-D", milestone_id="MS-T2", write_scope=["src/api/**"])
    # 同里程碑不重叠 → 通过
    _mk(client, task_payload, "W-E", write_scope=["docs/**"])

    # PATCH：把 W-E 的写范围改成与在制之外的任务重叠 → 409；清空写范围 → 200
    r = client.patch("/api/v1/tasks/W-E", json={"write_scope": ["src/api/router/**"]}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "scope_conflict"
    r = client.patch("/api/v1/tasks/W-E", json={"write_scope": []}, headers=OWNER)
    assert r.status_code == 200 and r.json()["task"]["write_scope"] == []

    # 门只在 todo / started 任务之间生效：W-A 取消后同名写范围可再建
    r = client.post("/api/v1/tasks/W-A/transition", json={"to": "cancelled", "reason": "改计划"}, headers=OWNER)
    assert r.status_code == 200
    _mk(client, task_payload, "W-F", write_scope=["src/api/**"])
