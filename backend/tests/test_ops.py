"""A6 / P-84：存活探针 /healthz 与就绪探针 /readyz（库可写、broker、在途请求数），写锁被占用时 503。"""
from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from taskcenter import __version__
from taskcenter.app import create_app
from taskcenter.config import Settings


def test_healthz_and_readyz_ok(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    b = r.json()
    assert b["ok"] is True and b["live"] is True and b["version"] == __version__
    assert b["pid"] and b["uptime_s"] >= 0

    r = client.get("/readyz")
    assert r.status_code == 200
    b = r.json()
    assert b["ready"] is True and b["coreReady"] is True and b["failing"] == []
    checks = b["checks"]
    assert checks["db_writable"] is True and checks["broker"] is True
    assert checks["inflight"] == 0 and checks["inflight_peak"] >= 0 and checks["inflight_limit"] == 64
    assert checks["sse_subscribers"] == 0 and checks["last_seq"] >= 0


def test_readyz_reports_db_write_lock_as_503(settings, client):
    # 另一个连接持有写锁（BEGIN IMMEDIATE）：/readyz 拿到写锁前等待 readyz_db_timeout 即判 db_writable=false
    conn = sqlite3.connect(settings.db_path, timeout=1)
    conn.execute("BEGIN IMMEDIATE")
    try:
        r = client.get("/readyz")
        assert r.status_code == 503
        b = r.json()
        assert b["ready"] is False and b["coreReady"] is False and b["failing"] == ["db_writable"]
        assert b["checks"]["db_writable"] is False and b["checks"]["db_error"]
        # 存活探针不触碰数据库：仍 200
        assert client.get("/healthz").status_code == 200
    finally:
        conn.rollback()
        conn.close()
    r = client.get("/readyz")
    assert r.status_code == 200 and r.json()["ready"] is True


def test_probes_do_not_require_token(tmp_path):
    st = Settings(db_path=str(tmp_path / "probe.db"), token="s3cret", web_dist=str(tmp_path / "nodist"))
    app = create_app(st)
    c = TestClient(app)
    assert c.get("/healthz").status_code == 200
    assert c.get("/readyz").status_code == 200
    # 业务接口在配置令牌后仍需认证（/api/v1/health 按设计豁免）
    assert c.get("/api/v1/summary").status_code == 401
    assert c.get("/api/v1/health").status_code == 200
    assert c.get("/api/v1/summary", headers={"X-TC-Token": "s3cret"}).status_code == 200
