"""运行配置：全部来自环境变量，带安全默认值。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = PROJECT_ROOT / "data" / "taskcenter.db"
WEB_DIST = PROJECT_ROOT / "web" / "dist"


@dataclass(frozen=True)
class Settings:
    db_path: str = str(DEFAULT_DB)
    token: str = ""
    heartbeat_ttl: int = 180
    stale_started_hours: float = 4.0
    review_aging_hours: float = 8.0
    cors_origins: tuple[str, ...] = ("http://127.0.0.1:5174", "http://localhost:5174")
    web_dist: str = str(WEB_DIST)
    # SSE 每订阅者有界队列容量与 Last-Event-ID 回放上限（P-68）
    sse_capacity: int = 1000
    sse_replay_limit: int = 500
    # /readyz 的在途请求饱和阈值（P-84 / A6）：超过时 coreReady 仍 true 但 ready=false、failing 含 inflight_saturated
    readyz_max_inflight: int = 64
    # /readyz 写锁探测的最长等待（秒）：获取不到 BEGIN IMMEDIATE 即判 db_writable=false
    readyz_db_timeout: float = 0.35

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.environ.get("TASK_CENTER_TOKEN", "").strip()
        cors = os.environ.get("TASK_CENTER_CORS", "").strip()
        origins = tuple(x.strip() for x in cors.split(",") if x.strip()) if cors else cls.cors_origins
        return cls(
            db_path=os.environ.get("TASK_CENTER_DB", str(DEFAULT_DB)),
            token=token,
            heartbeat_ttl=int(os.environ.get("TASK_CENTER_HEARTBEAT_TTL", "180")),
            stale_started_hours=float(os.environ.get("TASK_CENTER_STALE_HOURS", "4")),
            review_aging_hours=float(os.environ.get("TASK_CENTER_REVIEW_AGING_HOURS", "8")),
            cors_origins=origins,
            sse_capacity=max(1, int(os.environ.get("TASK_CENTER_SSE_CAPACITY", "1000"))),
            sse_replay_limit=max(1, int(os.environ.get("TASK_CENTER_SSE_REPLAY_LIMIT", "500"))),
            readyz_max_inflight=max(1, int(os.environ.get("TASK_CENTER_READYZ_MAX_INFLIGHT", "64"))),
            readyz_db_timeout=max(0.05, float(os.environ.get("TASK_CENTER_READYZ_DB_TIMEOUT", "0.35"))),
        )
