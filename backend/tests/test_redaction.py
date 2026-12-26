"""B1 / P-26：事件 / 评论 / 证据的密钥形态掩码（入库即脱敏，公网可见即已脱敏）。"""
from __future__ import annotations

from taskcenter import redaction as R
from conftest import M1, OWNER


def test_redact_text_patterns():
    cases = {
        "key sk-abcdefghijklmnopqrstuvwxyz123456": "sk-***",
        "Authorization: Bearer abcdefghijklmnop123456": "Bearer ***",
        "password=hunter2": "password=***",
        "db postgresql://admin:s3cr3t@10.0.0.1:5432/app": "postgresql://***:***@10.0.0.1:5432/app",
        "ghp_1234567890abcdefghij1234567890abcd": "gh*_***",
        "AKIAIOSFODNN7EXAMPLE": "AKIA***",
        "token: abcdef123456": "token: ***",
        "secret=topsecretvalue": "secret=***",
    }
    for raw, expect in cases.items():
        out, n = R.redact_text(raw)
        assert n >= 1, raw
        assert expect in out, (raw, out)
    # PEM 私钥块
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA...\n-----END RSA PRIVATE KEY-----"
    out, n = R.redact_text(pem)
    assert n == 1 and out == "[PRIVATE KEY REDACTED]"
    # 普通文本不误伤
    plain = "普通文本：pytest 49 passed；证据 docs/README.md:12-20；password 字段需脱敏"
    out, n = R.redact_text(plain)
    assert n == 0 and out == plain


def test_redact_data_nested():
    out, n = R.redact_data({"a": "token=abc12345", "b": ["sk-abcdefghijklmnopqrstuvwxyz123456", 1], "c": {"nested": "password=abc999"}})
    assert n >= 3
    assert out["a"] == "token=***" and out["b"][1] == 1
    assert "sk-***" in out["b"][0] and out["c"]["nested"] == "password=***"


def test_api_masks_comment_evidence_description(client, task):
    tid = task["id"]
    secret = "sk-abcdefghijklmnopqrstuvwxyz123456"
    r = client.post(f"/api/v1/tasks/{tid}/comment", json={"message": f"拉取用 key {secret}，password=topsecret99"}, headers=M1)
    assert r.status_code == 200, r.text
    ev = r.json()["events"][-1]
    assert secret not in ev["message"] and "topsecret99" not in ev["message"]
    assert "sk-***" in ev["message"] and "password=***" in ev["message"]
    assert ev["data"]["redactions"] >= 2
    # 事件接口同样脱敏（入库前已掩码，原文不落库）
    got = client.get(f"/api/v1/events?task_id={tid}").json()["events"]
    assert all(secret not in (e["message"] or "") for e in got)

    # 验收证据脱敏
    assert client.post(f"/api/v1/tasks/{tid}/transition", json={"to": "started"}, headers=M1).status_code == 200
    sid = f"{tid}.AC1"
    r = client.post(
        f"/api/v1/subtasks/{sid}/complete",
        json={"evidence": f"curl -H 'Authorization: Bearer abcdefghijklmnop123456' ok; key {secret}"},
        headers=M1,
    )
    assert r.status_code == 200, r.text
    sub = next(s for s in r.json()["subtasks"] if s["id"] == sid)
    assert secret not in sub["evidence"] and "abcdefghijklmnop123456" not in sub["evidence"]
    assert "Bearer ***" in sub["evidence"]

    # 任务说明脱敏
    r = client.patch(f"/api/v1/tasks/{tid}", json={"description": "配置：api_key=abcdef123456"}, headers=OWNER)
    assert r.status_code == 200, r.text
    desc = r.json()["task"]["description"]
    assert "abcdef123456" not in desc and "api_key=***" in desc
