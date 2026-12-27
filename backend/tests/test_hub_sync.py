"""V2 中枢对齐（hub sync）：双向增量同步、幂等去重、冲突以中枢为准、接口权限与配置。

用进程内假中枢（ThreadingHTTPServer，实现 /api/v1/export、/api/v1/tasks、/api/v1/tasks/<key>）验证协议。
"""
from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from taskcenter import hub_sync as H
from taskcenter import service as S
from taskcenter.app import create_app
from taskcenter.config import Settings
from taskcenter.seed import seed_agents
from conftest import M1, OWNER

TOKEN = "hub-test-token"

HUB_ALLOWED = {
    "todo": ("todo", "started", "blocked", "cancelled"),
    "started": ("started", "blocked", "review", "done", "cancelled"),
    "blocked": ("blocked", "started", "cancelled"),
    "review": ("review", "accepted", "rejected", "started", "cancelled"),
    "rejected": ("rejected", "started", "cancelled"),
    "accepted": ("accepted", "done", "cancelled"),
    "done": ("done",),
    "cancelled": ("cancelled",),
}


def _hub_now(offset_seconds: int = -120) -> str:
    """假中枢时间：默认比真实时间早 120s，保证本地写操作（now）在比较中更新；显式未来时间用 offset>0。"""
    return (datetime.now().astimezone().replace(microsecond=0) + timedelta(seconds=offset_seconds)).strftime("%Y-%m-%d %H:%M:%S")


class FakeHub:
    def __init__(self) -> None:
        self.url = ""
        self.tasks: list[dict] = []
        self.events: list[dict] = []
        self.acceptances: list[dict] = []
        self.calls: list[tuple[str, str, dict]] = []
        self.next_task = 100
        self.next_event = 1
        self.next_acc = 1

    def add_task(self, key: str, **kw) -> dict:
        tid = self.next_task
        self.next_task += 1
        now = kw.get("created_at") or _hub_now()
        t = {
            "id": tid, "key": key, "batch": kw.get("batch", "T"), "slot": kw.get("owner", ""),
            "title": kw.get("title") or key, "spec": kw.get("spec", ""), "status": kw.get("status", "todo"),
            "owner": kw.get("owner", ""), "reviewer": kw.get("reviewer", ""), "priority": kw.get("priority", 2),
            "due": kw.get("due", ""), "tags": kw.get("tags", ""), "round": "", "base_commit": kw.get("base_commit", ""),
            "write_scope": list(kw.get("write_scope") or []), "depends_on": list(kw.get("depends_on") or []),
            "meta": {}, "created_at": now, "created_by": kw.get("created_by", "W1"),
            "updated_at": kw.get("updated_at") or now, "version": int(kw.get("version", 1)),
        }
        self.tasks.append(t)
        return t

    def task(self, key: str) -> dict | None:
        return next((t for t in self.tasks if t["key"] == key), None)

    def add_event(self, task_id: int, kind: str, body: str, *, actor: str = "W1", ts: str | None = None, meta: dict | None = None) -> dict:
        eid = self.next_event
        self.next_event += 1
        ev = {"id": eid, "task_id": task_id, "ts": ts or _hub_now(), "actor": actor, "kind": kind, "body": body, "meta": meta or {}}
        self.events.append(ev)
        return ev

    def add_acceptance(self, task_id: int, verdict: str = "pass", *, reviewer: str = "W2", summary: str = "", ts: str | None = None) -> dict:
        aid = self.next_acc
        self.next_acc += 1
        acc = {"id": aid, "task_id": task_id, "ts": ts or _hub_now(), "reviewer": reviewer, "verdict": verdict,
               "summary": summary, "patch_sha256": "", "manifest_sha256": "", "meta": {}}
        self.acceptances.append(acc)
        return acc


def _make_handler(hub: FakeHub):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # noqa: D401 - 静默访问日志
            return

        def _send(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _auth(self) -> bool:
            if self.headers.get("X-Hub-Token") != TOKEN:
                self._send(401, {"error": "auth_required"})
                return False
            return True

        def _body(self) -> dict | None:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            try:
                return json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                return None

        def do_GET(self) -> None:  # noqa: N802
            hub.calls.append(("GET", self.path, {}))
            if not self._auth():
                return
            route = self.path.split("?", 1)[0]
            if route == "/api/v1/export":
                self._send(200, {
                    "exported_at": _hub_now(0), "schema_version": 2, "summary": {},
                    "tasks": [dict(t) for t in hub.tasks], "events": list(hub.events),
                    "acceptances": list(hub.acceptances), "agents": [], "package_events_count": 0,
                })
                return
            if route.startswith("/api/v1/tasks/"):
                rest = route.split("/api/v1/tasks/")[1]
                if rest.endswith("/events"):
                    t = hub.task(unquote(rest[: -len("/events")]))
                    if not t:
                        self._send(404, {"error": "not_found"})
                        return
                    items = [e for e in hub.events if e["task_id"] == t["id"]]
                    self._send(200, {"task_id": t["key"], "count": len(items), "items": items})
                    return
                t = hub.task(unquote(rest))
                if not t:
                    self._send(404, {"error": "not_found"})
                    return
                self._send(200, dict(t))
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            body = self._body()
            hub.calls.append(("POST", self.path, dict(body or {})))
            if not self._auth():
                return
            if body is None:
                self._send(400, {"error": "invalid_json"})
                return
            actor = self.headers.get("X-Actor") or ""
            if not actor:
                self._send(400, {"error": "actor_required"})
                return
            if self.path == "/api/v1/tasks":
                key = str(body.get("key") or "")
                if key and hub.task(key):
                    self._send(409, {"error": "key_exists"})
                    return
                t = hub.add_task(
                    key or f"auto-{hub.next_task}", title=body.get("title"), status=body.get("status") or "todo",
                    owner=body.get("owner") or "", reviewer=body.get("reviewer") or "", priority=int(body.get("priority") or 2),
                    spec=body.get("spec") or "", tags=body.get("tags") or "", write_scope=body.get("write_scope") or [],
                    depends_on=body.get("depends_on") or [], base_commit=body.get("base_commit") or "",
                    batch=body.get("batch") or "", updated_at=_hub_now(),
                )
                t["meta"] = body.get("meta") or {}
                hub.add_event(t["id"], "created", f"创建任务：{t['title']}", actor=actor, meta={"status": t["status"]})
                self._send(201, dict(t))
                return
            self._send(404, {"error": "not_found"})

        def do_PATCH(self) -> None:  # noqa: N802
            body = self._body()
            hub.calls.append(("PATCH", self.path, dict(body or {})))
            if not self._auth():
                return
            if body is None:
                self._send(400, {"error": "invalid_json"})
                return
            actor = self.headers.get("X-Actor") or ""
            if not actor:
                self._send(400, {"error": "actor_required"})
                return
            if not self.path.startswith("/api/v1/tasks/"):
                self._send(404, {"error": "not_found"})
                return
            t = hub.task(unquote(self.path.split("/api/v1/tasks/")[1]))
            if not t:
                self._send(404, {"error": "not_found"})
                return
            want = body.get("version")
            if want is not None and int(want) != int(t["version"]):
                self._send(409, {"error": "version_conflict", "message": f"version mismatch (current={t['version']})", "current_version": t["version"]})
                return
            new_status = body.get("status")
            if new_status is not None and new_status != t["status"]:
                if new_status not in HUB_ALLOWED.get(t["status"], ()):
                    self._send(409, {"error": "transition_not_allowed", "message": f"cannot move {t['status']} -> {new_status}", "current_status": t["status"]})
                    return
            changed = []
            for k in ("title", "spec", "owner", "reviewer", "priority", "due", "tags", "write_scope", "depends_on", "base_commit", "meta", "batch"):
                if k in body:
                    t[k] = body[k]
                    changed.append(k)
            if new_status is not None and new_status != t["status"]:
                old = t["status"]
                t["status"] = new_status
                hub.add_event(t["id"], "status_change", f"状态 {old} -> {new_status}", actor=actor, meta={"from": old, "to": new_status})
            elif changed:
                hub.add_event(t["id"], "note", "更新字段：" + ",".join(changed), actor=actor)
            t["version"] = int(t["version"]) + 1
            t["updated_at"] = _hub_now()
            self._send(200, dict(t))

    return Handler


@pytest.fixture()
def fake_hub():
    hub = FakeHub()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(hub))
    hub.url = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        yield hub
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def hub_app(settings: Settings, fake_hub: FakeHub):
    hs = replace(settings, hub_sync_url=fake_hub.url, hub_sync_token=TOKEN, hub_sync_actor="W1", hub_sync_interval=0.0)
    app = create_app(hs)
    db, broker = app.state.db, app.state.broker
    seed_agents(db, broker)
    S.create_mainline(db, broker, "W1", id="ML-T", name="测试主线", description="测试用", color="#3451b2", owner="W1")
    S.create_milestone(db, broker, "W1", id="MS-T", mainline_id="ML-T", name="测试里程碑", description="测试用")
    return app


def test_hub_sync_pulls_tasks_events_acceptances(hub_app, fake_hub: FakeHub):
    db, broker, hs = hub_app.state.db, hub_app.state.broker, hub_app.state.settings
    import_at = (datetime.now().astimezone() - timedelta(hours=2)).isoformat(timespec="seconds")
    old_iso = (datetime.now().astimezone() - timedelta(hours=1)).isoformat(timespec="seconds")
    with db.write() as conn:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('v2_import_at', ?)", (import_at,))
    # 本地既有导入任务（updated_at 早于中枢将来的更新）
    S.create_task(
        db, broker, "W1", milestone_id="MS-T", title="M1-03 本地旧标题", id="M1-03", description="本地旧说明",
        assignee="mavis-1", reviewer="W1", priority="P2", subtasks=[], source="v2-import", created_at=old_iso,
    )

    old_ts = (datetime.now().astimezone() - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
    future_ts = (datetime.now().astimezone() + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    t_old = fake_hub.add_task(
        "M1-03", title="M1-03 中枢新标题", status="review", owner="mavis-1", reviewer="W2", priority=1, spec="中枢规格",
        tags="历史,R2", write_scope=["a/**"], base_commit="deadbeef", updated_at=future_ts,
    )
    fake_hub.add_event(t_old["id"], "status_change", "状态 started -> review", ts=old_ts, meta={"from": "started", "to": "review"})  # 基线前：不重复导入
    fake_hub.add_event(t_old["id"], "status_change", "状态 todo -> review", ts=future_ts, meta={"from": "todo", "to": "review"})
    fake_hub.add_event(t_old["id"], "comment", "验收请复跑", ts=future_ts)

    t_new = fake_hub.add_task(
        "H-NEW", title="中枢新增任务", status="started", owner="mavis-2", reviewer="W2", priority=2, spec="新任务规格",
        tags="x,y", write_scope=["b/**"], depends_on=["M1-03"], base_commit="cafe", updated_at=future_ts,
    )
    fake_hub.add_event(t_new["id"], "created", "创建任务：中枢新增任务", ts=future_ts)
    fake_hub.add_event(t_new["id"], "status_change", "状态 todo -> started", ts=future_ts, meta={"from": "todo", "to": "started"})
    acc = fake_hub.add_acceptance(t_new["id"], "pass", reviewer="W2", summary="复核通过", ts=future_ts)
    # 中枢写验收记录时附带的 note 事件（meta.acceptance_id）：由 task.acceptance 表达，不应重复导入
    fake_hub.add_event(t_new["id"], "note", f"验收记录 #{acc['id']}：pass（W2）：复核通过", ts=future_ts, meta={"acceptance_id": acc["id"], "verdict": "pass"})

    summary = H.sync(db, broker, hs, "W1")
    assert summary["ok"] is True
    assert summary["pulled"]["created"] == 1 and summary["pulled"]["created_keys"] == ["H-NEW"]
    assert summary["pulled"]["updated"] == 1 and summary["pulled"]["updated_keys"] == ["M1-03"]
    assert summary["pulled"]["events"] == 4 and summary["pulled"]["acceptances"] == 1
    assert summary["pushed"] == {"created": 0, "updated": 0, "keys": []} and summary["warnings"] == []

    # 中枢独有任务：本地新建（字段映射 + 事件 + 验收记录）
    d_new = S.get_task_detail(db, "H-NEW")
    tn = d_new["task"]
    assert tn["status"] == "started" and tn["assignee"] == "mavis-2" and tn["reviewer"] == "W2"
    assert tn["base_commit"] == "cafe" and tn["write_scope"] == ["b/**"] and tn["depends_on"] == ["M1-03"]
    assert tn["tags"] == ["x", "y"] and tn["description"] == "新任务规格" and tn["source"] == "v2-sync"
    assert tn["milestone_id"] == "MS-T" and tn["priority"] == "P2"
    types = [e["type"] for e in d_new["events"]]
    assert {"task.created", "task.transitioned", "task.acceptance"} <= set(types)
    acc_ev = next(e for e in d_new["events"] if e["type"] == "task.acceptance")
    assert acc_ev["data"]["verdict"] == "pass" and acc_ev["data"]["reviewer"] == "W2" and "复核通过" in acc_ev["message"]
    assert not any(e["type"] == "task.comment" and "验收记录 #" in (e["message"] or "") for e in d_new["events"])
    assert not any(e["type"] == "task.comment" and "验收记录 #" in (e["message"] or "") for e in d_new["events"])

    # 既有任务：中枢更新回填 + task.synced 事件；基线前旧事件不重复导入
    d_old = S.get_task_detail(db, "M1-03")
    to = d_old["task"]
    assert to["status"] == "review" and to["title"] == "M1-03 中枢新标题" and to["reviewer"] == "W2"
    assert to["base_commit"] == "deadbeef" and to["write_scope"] == ["a/**"] and to["tags"] == ["历史", "R2"]
    assert to["priority"] == "P1" and to["description"] == "中枢规格"
    synced = [e for e in d_old["events"] if e["type"] == "task.synced"]
    assert len(synced) == 1 and synced[0]["from_status"] == "todo" and synced[0]["to_status"] == "review"
    assert "状态 待开始 → 待验收" in synced[0]["message"]
    trans = [e for e in d_old["events"] if e["type"] == "task.transitioned"]
    assert len(trans) == 1 and trans[0]["message"] == "状态 todo -> review"  # 基线前那条未重复导入
    assert any(e["type"] == "task.comment" and "验收请复跑" in e["message"] for e in d_old["events"])

    # 幂等：再同步无任何拉取/推送
    again = H.sync(db, broker, hs, "W1")
    assert again["pulled"] == {"created": 0, "created_keys": [], "updated": 0, "updated_keys": [], "events": 0, "acceptances": 0}
    assert again["pushed"] == {"created": 0, "updated": 0, "keys": []}
    with db.read() as conn:
        links = {r["task_id"]: dict(r) for r in conn.execute("SELECT * FROM hub_links").fetchall()}
    assert set(links) == {"M1-03", "H-NEW"}
    assert links["H-NEW"]["hub_version"] == t_new["version"] and links["H-NEW"]["hub_id"] == t_new["id"]


def test_hub_sync_pushes_local_tasks_and_updates(hub_app, fake_hub: FakeHub):
    db, broker, hs = hub_app.state.db, hub_app.state.broker, hub_app.state.settings
    S.create_task(
        db, broker, "W1", milestone_id="MS-T", title="本地新任务", id="T-LOC", description="本地说明",
        assignee="mavis-1", reviewer="W2", priority="P1", tags=["improvement", "A3"], write_scope=["tc/**"], subtasks=[],
    )
    # 本地新建 → 中枢建档
    s1 = H.sync(db, broker, hs, "W1")
    assert s1["pushed"]["created"] == 1 and s1["pushed"]["keys"] == ["T-LOC"] and s1["warnings"] == []
    h = fake_hub.task("T-LOC")
    assert h is not None
    assert h["title"] == "本地新任务" and h["spec"] == "本地说明" and h["status"] == "todo"
    assert h["owner"] == "mavis-1" and h["reviewer"] == "W2" and h["priority"] == 1
    assert h["tags"] == "improvement,A3" and h["write_scope"] == ["tc/**"] and h["batch"] == "taskcenter"
    assert h["meta"]["taskcenter"]["category"] == "meta" and h["meta"]["taskcenter"]["milestone_id"] == "MS-T"

    # 本地流转 → 只推差异字段（status）+ 带上次 hub version
    S.transition_task(db, broker, "T-LOC", to="started", actor_id="mavis-1")
    s2 = H.sync(db, broker, hs, "W1")
    assert s2["pushed"]["updated"] == 1 and s2["pushed"]["keys"] == ["T-LOC"]
    assert fake_hub.task("T-LOC")["status"] == "started"
    patches = [c for c in fake_hub.calls if c[0] == "PATCH" and c[1].endswith("/T-LOC")]
    assert set(patches[-1][2]) == {"status", "version"}

    # 本地改标题/评审人 → PATCH 只带差异字段
    S.update_task(db, broker, "W1", "T-LOC", {"title": "本地新任务（改）", "reviewer": "W1"})
    s3 = H.sync(db, broker, hs, "W1")
    assert s3["pushed"]["updated"] == 1 and s3["pushed"]["keys"] == ["T-LOC"]
    h = fake_hub.task("T-LOC")
    assert h["title"] == "本地新任务（改）" and h["reviewer"] == "W1" and h["status"] == "started"
    patches = [c for c in fake_hub.calls if c[0] == "PATCH" and c[1].endswith("/T-LOC")]
    assert set(patches[-1][2]) == {"title", "reviewer", "version"}

    # 无变化再同步：不推不拉，且推送产生的中枢回声事件不回灌本地时间线
    before = len(S.get_task_detail(db, "T-LOC")["events"])
    s4 = H.sync(db, broker, hs, "W1")
    assert s4["pushed"] == {"created": 0, "updated": 0, "keys": []} and s4["pulled"]["events"] == 0
    assert len(S.get_task_detail(db, "T-LOC")["events"]) == before
    # 本地时间线里没有中枢回声（"状态 todo -> started" 之类）
    assert all("状态 todo -> started" not in (e["message"] or "") for e in S.get_task_detail(db, "T-LOC")["events"])


def test_hub_sync_hub_wins_on_rejected_push_and_version_conflict(hub_app, fake_hub: FakeHub):
    db, broker, hs = hub_app.state.db, hub_app.state.broker, hub_app.state.settings
    S.create_task(db, broker, "W1", milestone_id="MS-T", title="冲突任务", id="T-R", assignee="mavis-1", reviewer="W2", subtasks=[])
    S.transition_task(db, broker, "T-R", to="started", actor_id="mavis-1")
    S.transition_task(db, broker, "T-R", to="review", actor_id="mavis-1")
    S.transition_task(db, broker, "T-R", to="accepted", actor_id="W2")
    H.sync(db, broker, hs, "W1")
    assert fake_hub.task("T-R")["status"] == "accepted"

    # 任务中心允许 accepted→started 重开（owner），但中枢 accepted 不可回 started → 推送被拒 → 以中枢为准回退
    S.transition_task(db, broker, "T-R", to="started", actor_id="W1", note="重开")
    s1 = H.sync(db, broker, hs, "W1")
    assert any(w["key"] == "T-R" and w["action"] == "update" and w["error"] == "transition_not_allowed" for w in s1["warnings"])
    d = S.get_task_detail(db, "T-R")
    assert d["task"]["status"] == "accepted"
    assert any(e["type"] == "task.synced" and e["from_status"] == "started" and e["to_status"] == "accepted" for e in d["events"])

    # 版本冲突：中枢被他人改过（version+1 且标题变，但 updated_at 仍早于本地）→ PATCH 409 → 以中枢为准
    h = fake_hub.task("T-R")
    h["title"] = "中枢他人改标题"
    h["version"] = int(h["version"]) + 1
    S.update_task(db, broker, "W1", "T-R", {"title": "本地改标题"})
    s2 = H.sync(db, broker, hs, "W1")
    assert any(w["key"] == "T-R" and w["error"] == "version_conflict" for w in s2["warnings"])
    assert S.get_task_detail(db, "T-R")["task"]["title"] == "中枢他人改标题"


def test_hub_sync_endpoint_permissions_and_status(hub_app, fake_hub: FakeHub):
    c = TestClient(hub_app)
    st = c.get("/api/v1/hub/sync").json()
    assert st["configured"] is True and st["auth_mode"] == "token" and st["interval_s"] == 0.0
    assert st["last_sync"] is None and st["links"] == 0 and st["tasks"] == 0

    r = c.post("/api/v1/hub/sync", json={})
    assert r.status_code == 400 and r.json()["error"] == "actor_required"
    r = c.post("/api/v1/hub/sync", json={}, headers=M1)
    assert r.status_code == 403 and r.json()["error"] == "forbidden"

    fake_hub.add_task("H-E1", title="中枢任务", status="todo", updated_at=_hub_now(-1800))
    r = c.post("/api/v1/hub/sync", json={}, headers=OWNER)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["pulled"]["created"] == 1 and body["pulled"]["created_keys"] == ["H-E1"]
    st2 = c.get("/api/v1/hub/sync").json()
    assert st2["last_sync"]["synced_at"] == body["synced_at"]
    assert st2["links"] == 1 and st2["tasks"] == 1 and st2["unlinked_tasks"] == 0


def test_hub_sync_not_configured(client):
    st = client.get("/api/v1/hub/sync").json()
    assert st["configured"] is False and st["last_sync"] is None and st["links"] == 0
    r = client.post("/api/v1/hub/sync", json={}, headers=OWNER)
    assert r.status_code == 409 and r.json()["error"] == "hub_not_configured"


def test_config_reads_hub_sync_json(tmp_path, monkeypatch):
    db_path = tmp_path / "data" / "taskcenter.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    (db_path.parent / "hub_sync.json").write_text(
        json.dumps({"url": "http://127.0.0.1:8000/", "token": "file-token", "actor": "W3", "interval_s": 120}), encoding="utf-8"
    )
    monkeypatch.setenv("TASK_CENTER_DB", str(db_path))
    s = Settings.from_env()
    assert s.hub_sync_url == "http://127.0.0.1:8000" and s.hub_sync_token == "file-token"
    assert s.hub_sync_actor == "W3" and s.hub_sync_interval == 120.0
    # 环境变量优先于文件
    monkeypatch.setenv("TASK_CENTER_HUB_URL", "http://10.0.0.9:8000/")
    monkeypatch.setenv("TASK_CENTER_HUB_ACTOR", "W1")
    s2 = Settings.from_env()
    assert s2.hub_sync_url == "http://10.0.0.9:8000" and s2.hub_sync_actor == "W1"
