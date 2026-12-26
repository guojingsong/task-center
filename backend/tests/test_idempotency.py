"""A4 / P-15：transition 的 expected_version 乐观锁与 idempotency_key 幂等键。"""
from __future__ import annotations

from conftest import M1


def test_expected_version_optimistic_lock(client, task):
    tid = task["id"]
    v0 = task["version"]
    # 版本不匹配 → 409 version_conflict（不产生事件）
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started", "expected_version": v0 + 5}, headers=M1)
    assert r.status_code == 409 and r.json()["error"] == "version_conflict"
    assert r.json()["detail"] == {"task_id": tid, "expected": v0 + 5, "actual": v0}
    d = client.get(f"/api/v1/tasks/{tid}").json()
    assert d["task"]["status"] == "todo" and d["task"]["version"] == v0

    # 正确版本 → 成功且版本 +1
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started", "expected_version": v0}, headers=M1)
    assert r.status_code == 200, r.text
    v1 = r.json()["task"]["version"]
    assert v1 == v0 + 1

    # 用旧版本再次提交（并发写入模拟）→ 409
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "blocked", "reason": "x", "expected_version": v0}, headers=M1)
    assert r.status_code == 409 and r.json()["error"] == "version_conflict"


def test_idempotency_key_replays_and_detects_conflict(client, task):
    tid = task["id"]
    body = {"to": "started", "note": "开工", "idempotency_key": "idem-start-1"}
    r1 = client.post(f"/api/v1/tasks/{tid}/transition", json=body, headers=M1)
    assert r1.status_code == 200 and "idempotent_replay" not in r1.json()
    v1 = r1.json()["task"]["version"]
    n_events = len(r1.json()["events"])

    # 同一 key 重复提交：200、idempotent_replay=true、版本与事件不变
    r2 = client.post(f"/api/v1/tasks/{tid}/transition", json=body, headers=M1)
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["idempotent_replay"] is True and d2["idempotency_key"] == "idem-start-1"
    assert d2["task"]["version"] == v1 and len(d2["events"]) == n_events
    assert d2["task"]["status"] == "started"

    # 同一 key 用于不同目标 → 409 idempotency_conflict
    r3 = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "review", "idempotency_key": "idem-start-1"}, headers=M1)
    assert r3.status_code == 409 and r3.json()["error"] == "idempotency_conflict"

    # 带旧 expected_version 的同 key 重试仍返回原结果（幂等判断先于乐观锁）
    r4 = client.post(f"/api/v1/tasks/{tid}/transition", json={**body, "expected_version": v1 - 1}, headers=M1)
    assert r4.status_code == 200 and r4.json().get("idempotent_replay") is True
    assert r4.json()["task"]["version"] == v1
