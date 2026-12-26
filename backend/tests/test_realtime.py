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


def test_broker_bounded_queue_overflow_and_single_encode():
    """P-68：每订阅者有界队列；满则显式 overflow 并移出广播集合；事件单次编码扇出。"""
    from taskcenter.broker import EventBroker

    async def scenario():
        b = EventBroker(capacity=2)
        slow = b.subscribe()
        assert b.subscriber_count == 1
        b.publish({"seq": 1, "type": "task.created", "message": "一"})
        b.publish({"seq": 2, "type": "task.updated", "message": "二"})
        # 队列已满（容量 2）；第三条到达 → 慢订阅者溢出并断开，不静默丢事件
        b.publish({"seq": 3, "type": "task.transitioned", "message": "三"})
        assert b.overflow_total == 1
        assert b.subscriber_count == 0
        assert slow.overflowed is True
        item = await slow.queue.get()
        assert item["kind"] == "overflow"
        assert item["frame"].startswith("event: overflow\ndata: ")
        payload = json.loads(item["frame"].split("data: ", 1)[1])
        assert payload == {"seq": 3, "capacity": 2, "reason": "subscriber_overflow"}
        assert slow.queue.empty()  # 积压被清空，只投递一条 overflow 帧
        assert b.last_seq == 3

        # 其他订阅者仍能正常收到（溢出不影响广播集合里的其他人）
        fast = b.subscribe()
        b.publish({"seq": 4, "type": "task.progress", "message": "四"})
        got = await fast.queue.get()
        assert got["kind"] == "event" and got["seq"] == 4
        assert got["frame"].startswith("id: 4\nevent: task_event\ndata: ")
        # 单次编码：帧内容等价于 EventBroker.encode_event(同一事件)
        assert got["frame"] == EventBroker.encode_event({"seq": 4, "type": "task.progress", "message": "四"})

        # 控制消息走同一队列；队列满同样按溢出处理
        small = EventBroker(capacity=1)
        s = small.subscribe()
        small.notify("hello", {"seq": 0})
        small.notify("resync", {"seq": 0})
        assert small.subscriber_count == 0
        ctrl = await s.queue.get()
        assert ctrl["kind"] == "overflow"

        b.unsubscribe(fast)
        assert b.subscriber_count == 0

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
        assert resp.getheader("X-Content-Type-Options") == "nosniff"
        assert resp.getheader("Cache-Control") == "no-cache, no-transform"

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


def _start_server(app):
    import uvicorn

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False, ws="none", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "uvicorn 未启动"
    return port, server, thread


def _read_sse(port: int, headers: dict[str, str] | None = None, timeout: float = 10.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.request("GET", "/api/v1/stream", headers={"Accept": "text/event-stream", **(headers or {})})
    resp = conn.getresponse()
    return conn, resp


def _collect(resp, predicate, limit_s: float = 8.0):
    """逐行读取 SSE，直到 predicate(lines) 为真；返回已读到的行。"""
    lines: list[str] = []
    end = time.time() + limit_s
    while time.time() < end:
        line = resp.readline().decode("utf-8").strip()
        if line:
            lines.append(line)
        if predicate(lines):
            return lines
    raise AssertionError("SSE 超时，已收到：\n" + "\n".join(lines[-20:]))


def test_sse_last_event_id_replays_missed_events(app):
    """P-68：带 Last-Event-ID 重连时，先按 seq 补发断线期间漏掉的事件，再发 hello 接实时流。"""
    from taskcenter import service as S

    db, broker = app.state.db, app.state.broker
    S.create_task(db, broker, "W1", milestone_id="MS-T", title="续传测试任务", id="T-REPLAY", assignee="mavis-1", reviewer="W2")
    port, server, thread = _start_server(app)
    try:
        # 断线期间（尚无订阅者）发生两次流转：产生了事件但没人收到
        for to, extra in (("started", {}), ("blocked", {"reason": "等依赖"})):
            poster = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            poster.request("POST", "/api/v1/tasks/T-REPLAY/transition", body=json.dumps({"to": to, **extra}).encode("utf-8"),
                           headers={"Content-Type": "application/json", "X-Actor": "mavis-1"})
            presp = poster.getresponse()
            assert presp.status == 200, presp.read().decode("utf-8")
            presp.read()
            poster.close()

        events = S.list_events(db, after_seq=0, limit=100)["events"]
        seqs = [e["seq"] for e in events if e["task_id"] == "T-REPLAY"]
        assert len(seqs) == 3
        resume_at = seqs[0]  # 客户端只见过 task.created，后两条（started / blocked）是漏掉的

        conn, resp = _read_sse(port, {"Last-Event-ID": str(resume_at)})
        assert resp.status == 200
        hello_ready = lambda ls: "event: hello" in ls and any(l.startswith("data: ") and '"replayed"' in l for l in ls)
        lines = _collect(resp, hello_ready)
        data_lines = [l for l in lines if l.startswith("data: ")]
        replayed = [json.loads(l[6:]) for l in data_lines]
        # 两条漏掉的事件按序补发，之后是 hello（seq 对齐、replayed=2）
        replayed_events = [e for e in replayed if e.get("entity_id") == "T-REPLAY" and "replayed" not in e]
        assert [e["seq"] for e in replayed_events] == seqs[1:]
        assert [e["to_status"] for e in replayed_events] == ["started", "blocked"]
        assert any(l == f"id: {seqs[1]}" for l in lines) and any(l == f"id: {seqs[2]}" for l in lines)
        assert lines.index(f"id: {seqs[1]}") < lines.index("event: hello")
        hello = replayed[-1]
        assert hello["replayed"] == 2 and hello["seq"] >= seqs[-1]
        conn.close()

        # 不带 Last-Event-ID 的连接：只发 hello（replayed=0），不回放历史事件
        conn2, resp2 = _read_sse(port, None)
        lines2 = _collect(resp2, hello_ready)
        assert not any(l.startswith("id: ") for l in lines2[: lines2.index("event: hello")])
        hello2 = json.loads([l for l in lines2 if l.startswith("data: ")][-1][6:])
        assert hello2["replayed"] == 0
        conn2.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_sse_replay_truncated_emits_overflow(tmp_path):
    """回放积压超过上限时不静默截断：发 event: overflow(reason=replay_truncated) + hello，由客户端全量刷新。"""
    from taskcenter import service as S
    from taskcenter.app import create_app
    from taskcenter.config import Settings
    from taskcenter.seed import seed_agents

    settings = Settings(db_path=str(tmp_path / "sse-replay.db"), token="", web_dist=str(tmp_path / "nodist"), sse_replay_limit=1)
    app = create_app(settings)
    db, broker = app.state.db, app.state.broker
    seed_agents(db, broker)
    S.create_mainline(db, broker, "W1", id="ML-T", name="测试主线", owner="W1")
    S.create_milestone(db, broker, "W1", id="MS-T", mainline_id="ML-T", name="测试里程碑")
    S.create_task(db, broker, "W1", milestone_id="MS-T", title="截断测试", id="T-TRUNC", assignee="mavis-1", reviewer="W2")
    for to in ("started",):
        S.transition_task(db, broker, "T-TRUNC", to=to, actor_id="mavis-1")
    S.transition_task(db, broker, "T-TRUNC", to="blocked", actor_id="mavis-1", reason="等待")

    port, server, thread = _start_server(app)
    try:
        conn, resp = _read_sse(port, {"Last-Event-ID": "1"})
        lines = _collect(resp, lambda ls: "event: hello" in ls)
        assert lines[0].startswith("retry: 3000")
        assert "event: overflow" in lines
        of_idx = lines.index("event: overflow")
        payload = json.loads(lines[of_idx + 1][6:])
        assert payload["reason"] == "replay_truncated" and payload["limit"] == 1 and payload["since"] == 1
        # 溢出帧在 hello 之前，且没有回放任何 task_event
        assert of_idx < lines.index("event: hello")
        assert "event: task_event" not in lines
        conn.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
