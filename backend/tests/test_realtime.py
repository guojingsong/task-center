"""实时通道测试：事件 broker、持久化序列号、SSE 端到端推送。"""
from __future__ import annotations

import asyncio
import http.client
import json
import socket
import threading
import time

import uvicorn

from conftest import M1, OWNER, REVIEWER


def test_broker_pub_sub_and_slow_consumer():
    from taskcenter.broker import EventBroker

    async def scenario():
        b = EventBroker()
        q1 = b.subscribe()
        q2 = b.subscribe()
        assert b.subscriber_count == 2
        b.publish({"seq": 1, "type": "task.transitioned"})
        b.notify("hello", {"seq": 1})
        assert (await q1.get())["seq"] == 1
        assert (await q1.get())["type"] == "hello"
        assert (await q2.get())["seq"] == 1
        # 慢消费者队列满时丢最旧，保留最新
        small: asyncio.Queue = asyncio.Queue(maxsize=1)
        b._subscribers.add(small)
        b.publish({"seq": 2})
        b.publish({"seq": 3})
        assert (await small.get())["seq"] == 3
        b.unsubscribe(q1)
        assert b.subscriber_count == 2
        assert b.last_seq == 3

    asyncio.run(scenario())


def test_event_seq_monotonic_and_filtered(client, task):
    tid = task["id"]
    seqs = []
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200
    evs = client.get(f"/api/v1/events?task_id={tid}").json()["events"]
    seqs = [e["seq"] for e in evs]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert all(e["task_id"] == tid for e in evs)
    assert evs[-1]["data"]["verb"] == "start"
    assert client.get(f"/api/v1/events?after_seq={seqs[-1]}").json()["events"] == []


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_sse_end_to_end(app, tmp_path):
    """真实起 uvicorn：连接 /api/v1/stream，收到 hello，再触发一次流转，应在流上收到对应事件。"""
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False, ws="none", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "uvicorn 未启动"

    try:
        # 准备数据（走应用对象直接创建，随后用 HTTP 触发流转）
        from taskcenter import service as S

        db, broker = app.state.db, app.state.broker
        detail = S.create_task(db, broker, "W1", milestone_id="MS-T", title="SSE 测试任务", id="T-SSE", assignee="mavis-1", reviewer="W2")
        assert detail["task"]["id"] == "T-SSE"

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/api/v1/stream", headers={"Accept": "text/event-stream"})
        resp = conn.getresponse()
        assert resp.status == 200
        assert resp.getheader("Content-Type", "").startswith("text/event-stream")

        lines: list[str] = []

        def read_until(predicate, limit_s: float = 8.0) -> None:
            end = time.time() + limit_s
            while time.time() < end:
                line = resp.readline().decode("utf-8").strip()
                lines.append(line)
                if predicate(line):
                    return
            raise AssertionError("SSE 超时，已收到：\n" + "\n".join(lines[-20:]))

        read_until(lambda l: l.startswith("data: ") and '"ts"' in l and '"seq"' in l)
        hello = json.loads(next(l for l in reversed(lines) if l.startswith("data: "))[6:])
        assert hello["seq"] >= 1
        assert "event: hello" in lines

        # 用另一个连接触发状态流转
        body = json.dumps({"to": "started", "note": "SSE 触发"}).encode("utf-8")
        poster = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        poster.request("POST", "/api/v1/tasks/T-SSE/transition", body=body, headers={"Content-Type": "application/json", "X-Actor": "mavis-1"})
        presp = poster.getresponse()
        assert presp.status == 200, presp.read().decode("utf-8")
        presp.read()
        poster.close()

        read_until(lambda l: l.startswith("data: ") and "task.transitioned" in l)
        event_data = json.loads(next(l for l in reversed(lines) if l.startswith("data: "))[6:])
        assert event_data["task_id"] == "T-SSE" and event_data["to_status"] == "started" and event_data["actor"] == "mavis-1"
        assert event_data["data"]["verb"] == "start"
        # 带 id: 行，便于断线续传
        assert any(l == f"id: {event_data['seq']}" for l in lines)
        conn.close()
        # 连接断开后订阅者被清理
        deadline = time.time() + 5
        while broker.subscriber_count and time.time() < deadline:
            time.sleep(0.05)
        assert broker.subscriber_count == 0
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_stream_requires_token_when_configured(tmp_path):
    from fastapi.testclient import TestClient

    from taskcenter.app import create_app
    from taskcenter.config import Settings
    from taskcenter.seed import seed_agents

    app = create_app(Settings(db_path=str(tmp_path / "sse-auth.db"), token="tok", web_dist=str(tmp_path / "nodist")))
    seed_agents(app.state.db)
    c = TestClient(app)
    r = c.get("/api/v1/stream")
    assert r.status_code == 401
