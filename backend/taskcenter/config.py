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
        )
