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
    assert {"w1_patrol", "w1_events", "m1", "m2", "m3", "selftest"} <= set(ids)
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
