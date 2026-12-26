"""A3 / P-77·P-19：提交验收的证据门、验收项测试证据（tests）、裁定（Ruling）评论。

口径（owner 未拍板时采用的默认，见改进点页 A3）：② 保留执行体/负责人可勾选验收项，
但 submit 增加证据门——任何已完成的验收项没有 evidence 时返回 409 evidence_missing。
"""
from __future__ import annotations

from conftest import M1, REVIEWER


def test_submit_requires_evidence_and_tests_recorded(client, task):
    tid = task["id"]
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200
    d = client.get(f"/api/v1/tasks/{tid}").json()
    s1, s2 = d["subtasks"][0]["id"], d["subtasks"][1]["id"]

    # 失败不记账（P-77）：测试退出码非 0 时拒绝把验收项记为完成
    r = client.post(
        f"/api/v1/subtasks/{s1}/complete",
        json={"evidence": "pytest -q 输出 2 failed", "tests": {"cmd": "pytest -q", "exit_code": 1}},
        headers=M1,
    )
    assert r.status_code == 409 and r.json()["error"] == "tests_failed"
    assert client.get(f"/api/v1/tasks/{tid}").json()["subtasks"][0]["done"] is False

    # 测试通过：带证据 + tests{cmd, exit_code}
    r = client.post(
        f"/api/v1/subtasks/{s1}/complete",
        json={"evidence": "pytest -q → 49 passed", "tests": {"cmd": "pytest -q", "exit_code": 0}},
        headers=M1,
    )
    assert r.status_code == 200, r.text
    sub1 = next(s for s in r.json()["subtasks"] if s["id"] == s1)
    assert sub1["done"] is True and sub1["tests"] == {"cmd": "pytest -q", "exit_code": 0}
    comp = [e for e in r.json()["events"] if e["type"] == "subtask.completed"][-1]
    assert comp["data"]["tests"] == {"cmd": "pytest -q", "exit_code": 0}

    # 口径②：第二项不带证据仍可勾选（不改勾选归属），但 submit 被证据门拦下
    r = client.post(f"/api/v1/subtasks/{s2}/complete", json={}, headers=M1)
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "review"}, headers=M1)
    assert r.status_code == 409 and r.json()["error"] == "evidence_missing"
    detail = r.json()["detail"]
    assert [m["id"] for m in detail["missing"]] == [s2] and detail["done"] == 2

    # 重开补齐证据后可提交
    assert client.post(f"/api/v1/subtasks/{s2}/reopen", json={}, headers=M1).status_code == 200
    r = client.post(f"/api/v1/subtasks/{s2}/complete", json={"evidence": "docs/README.md:1-20"}, headers=M1)
    assert r.status_code == 200
    r = client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "review"}, headers=M1)
    assert r.status_code == 200, r.text
    assert r.json()["task"]["status"] == "review"


def test_invalid_tests_payload_rejected_and_mask_cmd(client, task):
    tid = task["id"]
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200
    sid = f"{tid}.AC1"
    r = client.post(f"/api/v1/subtasks/{sid}/complete", json={"evidence": "x", "tests": {"cmd": "pytest", "exit_code": "0"}}, headers=M1)
    assert r.status_code == 422 and r.json()["error"] == "invalid_tests"
    r = client.post(f"/api/v1/subtasks/{sid}/complete", json={"evidence": "x", "tests": "pytest -q"}, headers=M1)
    # 非对象在请求体校验层即被拒绝（422）
    assert r.status_code == 422 and r.json()["error"] in ("invalid_tests", "validation_error")
    # tests.cmd 里的密钥形态同样脱敏（B1）
    r = client.post(
        f"/api/v1/subtasks/{sid}/complete",
        json={"evidence": "ok", "tests": {"cmd": "curl -H 'Authorization: Bearer abcdefghijklmnop123' http://x", "exit_code": 0}},
        headers=M1,
    )
    assert r.status_code == 200, r.text
    sub = next(s for s in r.json()["subtasks"] if s["id"] == sid)
    assert "abcdefghijklmnop123" not in sub["tests"]["cmd"] and "***" in sub["tests"]["cmd"]


def test_ruling_comment_and_meta_labels(client, task):
    tid = task["id"]
    r = client.post(f"/api/v1/tasks/{tid}/comment", json={"message": "按方案 B 处理"}, headers=M1)
    assert r.status_code == 200 and r.json()["events"][-1]["type"] == "task.comment"
    r = client.post(
        f"/api/v1/tasks/{tid}/comment",
        json={"message": "口径裁定：证据门只拦 submit，不拦勾选", "kind": "ruling"},
        headers=REVIEWER,
    )
    assert r.status_code == 200, r.text
    ev = r.json()["events"][-1]
    assert ev["type"] == "task.ruling" and ev["data"]["kind"] == "ruling" and ev["actor"] == "W2"
    r = client.post(f"/api/v1/tasks/{tid}/comment", json={"message": "x", "kind": "bogus"}, headers=M1)
    assert r.status_code == 422 and r.json()["error"] == "invalid_kind"
    labels = client.get("/api/v1/meta").json()["event_labels"]
    assert labels["task.ruling"] == "裁定（Ruling）"
    assert labels["task.handed_off"] == "控制权转移"
    assert labels["task.reaped"] == "显式回收"
