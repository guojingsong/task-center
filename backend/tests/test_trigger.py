"""触发调用（任务中心 → TTT 触发台）接口测试。"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from taskcenter import triggers as TR
from taskcenter.app import create_app
from taskcenter.config import Settings
from taskcenter.seed import seed_agents

OWNER = {"X-Actor": "W1"}
M1 = {"X-Actor": "mavis-1"}


def _client(tmp_path: Path, upstream: str = "http://127.0.0.1:18891"):
    settings = replace(
        Settings(db_path=str(tmp_path / "tc-trig.db"), token="", web_dist=str(tmp_path / "no-dist")),
        trigger_upstream=upstream,
    )
    app = create_app(settings)
    seed_agents(app.state.db, app.state.broker)
    return TestClient(app)


def test_trigger_presets_permissions_and_forwarding(tmp_path: Path, monkeypatch):
    client = _client(tmp_path)
    seen: dict = {}

    def fake_call(settings, method, path, payload=None, timeout=120.0):
        seen[(method, path)] = payload
        if path == "/api/health":
            return {"ok": True, "presets": []}
        if path == "/api/trigger":
            return {"ok": True, "rc": 0, "detail": "verified: session x status=working", "event": "MANUAL-1"}
        if path == "/api/recent":
            return {"items": [{"ts": "11:00:00", "target": "wb", "head": "W1 事件巡检", "ok": True}]}
        raise AssertionError("unexpected path %s" % path)

    monkeypatch.setattr(TR, "_call", fake_call)
    r = client.get("/api/v1/trigger/presets")
    assert r.status_code == 200 and r.json()["available"] is True
    ids = [p["id"] for p in r.json()["presets"]]
    assert {"w1_patrol", "w1_events", "m1", "m2", "m3", "m4", "m5", "m6", "selftest"} <= set(ids)
    assert all(p["target"] == "mobile" for p in r.json()["presets"] if p["id"] in ("m4", "m5", "m6"))
    # 权限：非 owner 403；缺 actor 400
    assert client.post("/api/v1/trigger", json={"preset": "w1_patrol"}, headers=M1).status_code == 403
    assert client.post("/api/v1/trigger", json={"preset": "w1_patrol"}).status_code == 400
    # 预设转发
    r = client.post("/api/v1/trigger", json={"preset": "w1_patrol"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["requested_by"] == "W1" and r.json()["preset"] == "w1_patrol"
    assert seen[("POST", "/api/trigger")] == {"preset": "w1_patrol"}
    # 自定义转发
    r = client.post("/api/v1/trigger", json={"preset": "custom", "target": "marvis", "text": "mavis-1 跑一轮"}, headers=OWNER)
    assert r.status_code == 200
    body = seen[("POST", "/api/trigger")]
    assert body["text"] == "mavis-1 跑一轮" and body["target"] == "marvis"
    # 参数校验
    assert client.post("/api/v1/trigger", json={"preset": "nope"}, headers=OWNER).status_code == 422
    assert client.post("/api/v1/trigger", json={"preset": "custom", "text": ""}, headers=OWNER).status_code == 422
    assert client.post("/api/v1/trigger", json={"preset": "custom", "target": "xx", "text": "a"}, headers=OWNER).status_code == 422
    # 最近触发
    r = client.get("/api/v1/trigger/recent")
    assert r.status_code == 200 and r.json()["items"][0]["head"] == "W1 事件巡检"


def test_trigger_without_upstream_returns_503(tmp_path: Path, monkeypatch):
    client = _client(tmp_path, upstream="")
    r = client.get("/api/v1/trigger/presets")
    assert r.status_code == 200 and r.json()["available"] is False
    r = client.post("/api/v1/trigger", json={"preset": "selftest"}, headers=OWNER)
    assert r.status_code == 503
    r = client.get("/api/v1/trigger/recent")
    assert r.status_code == 200 and r.json()["items"] == [] and "warning" in r.json()


def test_timers_list_and_toggle_proxy(tmp_path: Path, monkeypatch):
    client = _client(tmp_path)
    calls: list = []

    def fake_call(settings, method, path, payload=None, timeout=120.0):
        calls.append((method, path, payload))
        if method == "GET" and path == "/api/timers":
            return {"available": True, "identity": "e8e8869f-xxxx", "timers": [
                {"id": "t1", "name": "W1 值守巡检（档 C）", "status": "ACTIVE", "active": True, "next_run": "12-28 12:11"}]}
        if method == "POST" and path == "/api/timers":
            return {"ok": True, "action": payload.get("action"), "n": len(payload.get("ids") or []) or 1, "changed": []}
        raise AssertionError(path)

    monkeypatch.setattr(TR, "_call", fake_call)
    r = client.get("/api/v1/trigger/timers")
    assert r.status_code == 200 and r.json()["available"] is True
    assert r.json()["timers"][0]["name"].startswith("W1")
    # 仅 owner
    assert client.post("/api/v1/trigger/timers", json={"action": "pause", "ids": ["t1"]}, headers=M1).status_code == 403
    assert client.post("/api/v1/trigger/timers", json={"action": "pause", "ids": ["t1"]}).status_code == 400
    # 单条停用 / 启用
    r = client.post("/api/v1/trigger/timers", json={"action": "pause", "ids": ["t1"]}, headers=OWNER)
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["requested_by"] == "W1"
    r = client.post("/api/v1/trigger/timers", json={"action": "resume", "ids": ["t1"]}, headers=OWNER)
    assert r.status_code == 200 and r.json()["action"] == "resume"
    # 全部
    r = client.post("/api/v1/trigger/timers", json={"action": "pause_all"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["action"] == "pause_all"
    # 非法 action 422（且不转发）
    n_before = len(calls)
    assert client.post("/api/v1/trigger/timers", json={"action": "kill"}, headers=OWNER).status_code == 422
    assert len(calls) == n_before


def test_marvis_timers_list_and_toggle_proxy(tmp_path: Path, monkeypatch):
    client = _client(tmp_path)
    calls: list = []

    def fake_call(settings, method, path, payload=None, timeout=120.0):
        calls.append((method, path, payload))
        if method == "GET" and path == "/api/marvis/timers":
            return {"available": True, "dir": "X/schedules", "timers": [
                {"id": "14_1_1", "name": "M1-定时值守A", "status": 1, "active": True,
                 "time_value": "0 0 * * * * *", "type": "cron", "n_exec": 10, "last_exec": "2026-12-26 16:00", "file": "14_1_1.yaml"}]}
        if method == "POST" and path == "/api/marvis/timers":
            return {"ok": True, "action": payload.get("action"), "n": 1, "changed": [], "note": "yaml"}
        raise AssertionError(path)

    monkeypatch.setattr(TR, "_call", fake_call)
    r = client.get("/api/v1/trigger/marvis-timers")
    assert r.status_code == 200 and r.json()["available"] is True
    assert r.json()["timers"][0]["id"] == "14_1_1"
    assert client.post("/api/v1/trigger/marvis-timers", json={"action": "pause", "ids": ["14_1_1"]}, headers=M1).status_code == 403
    assert client.post("/api/v1/trigger/marvis-timers", json={"action": "pause", "ids": ["14_1_1"]}).status_code == 400
    r = client.post("/api/v1/trigger/marvis-timers", json={"action": "pause", "ids": ["14_1_1"]}, headers=OWNER)
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["requested_by"] == "W1"
    r = client.post("/api/v1/trigger/marvis-timers", json={"action": "resume_all"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["action"] == "resume_all"
    n_before = len(calls)
    assert client.post("/api/v1/trigger/marvis-timers", json={"action": "kill"}, headers=OWNER).status_code == 422
    assert len(calls) == n_before
