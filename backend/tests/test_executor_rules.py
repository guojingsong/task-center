"""执行体规则管理（3 台机器 + 9 个槽位 + 提示词生成/托管写入）接口测试。"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from taskcenter.app import create_app
from taskcenter.config import Settings
from taskcenter.seed import seed_agents

OWNER = {"X-Actor": "W1"}
M1 = {"X-Actor": "mavis-1"}


def _client(tmp_path: Path, runtime_dir: Path, prepare: bool = True):
    if prepare:
        runtime_dir.mkdir(parents=True, exist_ok=True)
    settings = replace(
        Settings(db_path=str(tmp_path / "tc-exec.db"), token="", web_dist=str(tmp_path / "no-dist")),
        runtime_dir=str(runtime_dir),
    )
    app = create_app(settings)
    seed_agents(app.state.db, app.state.broker)
    return TestClient(app)


def test_executors_seed_three_machines_and_nine_slots(tmp_path: Path):
    client = _client(tmp_path, tmp_path / "_runtime")
    data = client.get("/api/v1/executors").json()
    assert [m["id"] for m in data["machines"]] == ["TTT", "MOBILE", "CLOUD"]
    slots = {s["id"]: s for s in data["slots"]}
    assert list(slots) == ["W1", "W2", "W3", "M1", "M2", "M3", "M4", "M5", "M6"]
    assert slots["W1"]["machine_id"] == "TTT" and slots["W3"]["machine_id"] == "CLOUD"
    assert slots["M4"]["machine_id"] == "MOBILE" and slots["M4"]["agent_id"] == "mavis-4"
    # 生成提示词带各自机器路径与职责
    assert "L:/githubworkspace/云匠矩阵-V2.0" in slots["W1"]["generated_prompt"]
    assert "Z:/githubworkspace/云匠矩阵-V2.0" in slots["M4"]["generated_prompt"]
    assert "C:/rhgc/w3/inbox/" in slots["W3"]["generated_prompt"]
    assert "主控" in slots["W1"]["generated_prompt"]
    # 机器设定字段齐备（共享目录 / 盘符映射 / ssh / 外网 / github）
    ttt = next(m for m in data["machines"] if m["id"] == "TTT")
    for key in ("shared_dir", "drive_map", "ssh_access", "public_net", "github_use"):
        assert ttt[key]
    assert data["global"]["rules"]


def test_executors_patch_permissions_and_effect(tmp_path: Path):
    client = _client(tmp_path, tmp_path / "_runtime")
    # 非 owner 拒绝
    r = client.patch("/api/v1/executors/machines/TTT", json={"notes": "x"}, headers=M1)
    assert r.status_code == 403
    r = client.patch("/api/v1/executors/slots/W1", json={"title": "x"}, headers=M1)
    assert r.status_code == 403
    # 未提供 actor 400
    assert client.patch("/api/v1/executors/machines/TTT", json={"notes": "x"}).status_code == 400
    # owner 修改机器与槽位
    r = client.patch("/api/v1/executors/machines/TTT", json={"python_path": "C:/Py312/python.exe"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["python_path"] == "C:/Py312/python.exe"
    r = client.patch("/api/v1/executors/slots/M1", json={"trigger_text": ":01 / :31", "duties": "新职责"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["trigger_text"] == ":01 / :31"
    data = client.get("/api/v1/executors").json()
    w1 = next(s for s in data["slots"] if s["id"] == "W1")
    assert "C:/Py312/python.exe" in w1["generated_prompt"]
    m1 = next(s for s in data["slots"] if s["id"] == "M1")
    assert "新职责" in m1["generated_prompt"] and ":01 / :31" in m1["generated_prompt"]
    # 非法引用
    assert client.patch("/api/v1/executors/machines/NOPE", json={"notes": "x"}, headers=OWNER).status_code == 404
    assert client.patch("/api/v1/executors/slots/NOPE", json={"title": "x"}, headers=OWNER).status_code == 404
    assert client.patch("/api/v1/executors/slots/W1", json={"machine_id": "NOPE"}, headers=OWNER).status_code == 422


def test_executors_global_rules_and_prompt_write(tmp_path: Path):
    runtime = tmp_path / "_runtime"
    client = _client(tmp_path, runtime)
    # 更新全局红线
    r = client.put("/api/v1/executors/global", json={"rules": "- 红线A：不得越权\n- 红线B：留证据"}, headers=OWNER)
    assert r.status_code == 200 and "不得越权" in r.json()["rules"]
    # 预览：初始未托管 → dirty
    pv = client.get("/api/v1/executors/slots/W1/prompt").json()
    assert pv["dirty"] is True and "红线A" in pv["text"] and pv["file_exists"] is False
    # 非 owner 写入拒绝
    assert client.post("/api/v1/executors/slots/W1/prompt/write", json={}, headers=M1).status_code == 403
    # owner 写入
    res = client.post("/api/v1/executors/slots/W1/prompt/write", json={}, headers=OWNER).json()
    assert res["file_written"] is True and res["warning"] == ""
    p = runtime / "plan" / "executor-prompts" / "W1.md"
    assert p.is_file() and "红线B：留证据" in p.read_text(encoding="utf-8")
    snap = runtime / "plan" / "executor-rules.json"
    assert snap.is_file() and '"schema": "v2-executor-rules/1"' in snap.read_text(encoding="utf-8")
    # 写后不再 dirty，文件存在
    pv2 = client.get("/api/v1/executors/slots/W1/prompt").json()
    assert pv2["dirty"] is False and pv2["file_exists"] is True
    # 自定义文本写入
    res2 = client.post("/api/v1/executors/slots/W3/prompt/write", json={"text": "# 自定义 W3 提示词\n只做复核。"}, headers=OWNER).json()
    assert res2["file_written"] is True
    assert (runtime / "plan" / "executor-prompts" / "W3.md").read_text(encoding="utf-8").startswith("# 自定义 W3")
    # 槽位再改设定后提示词回到 dirty
    client.patch("/api/v1/executors/slots/W1", json={"duties": "改职责"}, headers=OWNER)
    assert client.get("/api/v1/executors/slots/W1/prompt").json()["dirty"] is True


def test_executors_runtime_unavailable_graceful(tmp_path: Path):
    runtime = tmp_path / "no-such-runtime"
    client = _client(tmp_path, runtime, prepare=False)
    res = client.post("/api/v1/executors/slots/W2/prompt/write", json={}, headers=OWNER).json()
    assert res["file_written"] is False and "不可用" in res["warning"]
    data = client.get("/api/v1/executors").json()
    assert data["runtime"]["available"] is False
    w2 = next(s for s in data["slots"] if s["id"] == "W2")
    assert w2["managed_prompt"].startswith("# 执行体提示词 · W2")


def test_schedule_prompt_generation_and_write(tmp_path: Path):
    runtime = tmp_path / "_runtime"
    client = _client(tmp_path, runtime)
    data = client.get("/api/v1/executors").json()
    slots = {s["id"]: s for s in data["slots"]}
    # WorkBuddy 槽位：四档触发分 + 短句提示词 + 引擎行为提醒
    w1 = slots["W1"]["generated_schedule_prompt"]
    assert "建立定时任务的提示词" in w1 and ":06" in w1 and ":58" in w1 and "4 条" in w1
    assert "FREQ=HOURLY;INTERVAL=1" in w1 and "BYMINUTE" in w1 and "validFrom" in w1
    assert "W1-值守巡检.md" in w1
    # 马维斯槽位：A/B 两条 + time_value + 自包含块
    m1 = slots["M1"]["generated_schedule_prompt"]
    assert "马维斯定时任务" in m1 and "0 0 * * * * *" in m1 and "0 30 * * * * *" in m1 and "块①" in m1
    m4 = slots["M4"]["generated_schedule_prompt"]
    assert "0 5 * * * * *" in m4 and "0 35 * * * * *" in m4 and "移动云电脑" in m4
    # W3 事件驱动：明确不建定时
    assert "不需要建立定时任务" in slots["W3"]["generated_schedule_prompt"]
    # 预览含 schedule_text
    pv = client.get("/api/v1/executors/slots/W2/prompt").json()
    assert ":11" in pv["schedule_text"] and pv["schedule_dirty"] is True
    # 写入定时任务提示词（kind=schedule）
    r = client.post("/api/v1/executors/slots/W2/prompt/write", json={"kind": "schedule"}, headers=OWNER)
    assert r.status_code == 200
    res = r.json()
    assert res["kind"] == "schedule" and res["file_written"] is True
    p = runtime / "plan" / "executor-prompts" / "W2-schedule.md"
    assert p.is_file() and "建立定时任务的提示词 · W2" in p.read_text(encoding="utf-8")
    pv2 = client.get("/api/v1/executors/slots/W2/prompt").json()
    assert pv2["schedule_dirty"] is False and pv2["schedule_file_exists"] is True
    # 执行体提示词本身未被覆盖
    assert pv2["dirty"] is True and pv2["file_exists"] is False
    # 修改触发分后重新变 dirty
    r = client.patch("/api/v1/executors/slots/W2", json={"trigger_minutes": "12,27,42,57", "task_count": 4}, headers=OWNER)
    assert r.status_code == 200
    pv3 = client.get("/api/v1/executors/slots/W2/prompt").json()
    assert pv3["schedule_dirty"] is True and ":12" in pv3["schedule_text"]
    # 非 owner 不能写定时任务提示词
    assert client.post("/api/v1/executors/slots/W2/prompt/write", json={"kind": "schedule"}, headers=M1).status_code == 403
