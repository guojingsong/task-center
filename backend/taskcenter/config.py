"""运行配置：全部来自环境变量，带安全默认值；V2 中枢同步还支持 data/hub_sync.json（env 优先）。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = PROJECT_ROOT / "data" / "taskcenter.db"
WEB_DIST = PROJECT_ROOT / "web" / "dist"


def _default_runtime_dir() -> Path:
    """托管提示词落盘目录：源码仓部署用仓库根/_runtime；独立部署（如 W3 C:/rhgc/task-center）用部署目录/_runtime。"""
    repo_runtime = PROJECT_ROOT.parent.parent / "_runtime"
    if repo_runtime.is_dir():
        return repo_runtime
    return PROJECT_ROOT / "_runtime"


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
    # V2 任务中枢对齐（hub sync）：URL / 凭证（X-Hub-Token 或 Basic）/ 同步身份 / 周期秒（0=仅手动与写后触发）
    hub_sync_url: str = ""
    hub_sync_token: str = ""
    hub_sync_basic: str = ""
    hub_sync_actor: str = "W1"
    hub_sync_interval: float = 0.0
    # 执行体规则管理：托管提示词写入的 _runtime 目录（默认仓库根/_runtime；W3 等无共享盘部署可置空或指到可写目录）
    runtime_dir: str = ""
    # 触发调用上游：TTT 触发台（trigger_server.py 8911）；W3 经 ssh -R 映射到 127.0.0.1:18891
    trigger_upstream: str = "http://127.0.0.1:18891"

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.environ.get("TASK_CENTER_TOKEN", "").strip()
        cors = os.environ.get("TASK_CENTER_CORS", "").strip()
        origins = tuple(x.strip() for x in cors.split(",") if x.strip()) if cors else cls.cors_origins
        db_path = os.environ.get("TASK_CENTER_DB", str(DEFAULT_DB))
        # data/hub_sync.json（与库同目录；不入库）：{"url", "token"|"basic", "actor", "interval_s"}
        hub_file = Path(db_path).expanduser().parent / "hub_sync.json"
        file_cfg: dict = {}
        if hub_file.is_file():
            try:
                loaded = json.loads(hub_file.read_text(encoding="utf-8"))
                file_cfg = loaded if isinstance(loaded, dict) else {}
            except Exception:
                file_cfg = {}

        def _hub_str(env_key: str, file_key: str, default: str = "") -> str:
            raw = os.environ.get(env_key)
            if raw is not None and raw.strip() != "":
                return raw.strip()
            val = file_cfg.get(file_key, default)
            return str(val).strip() if val is not None else ""

        def _hub_float(env_key: str, file_key: str, default: float = 0.0) -> float:
            raw = os.environ.get(env_key)
            if raw is not None and raw.strip() != "":
                try:
                    return float(raw)
                except ValueError:
                    return default
            val = file_cfg.get(file_key)
            try:
                return float(val) if val is not None and str(val).strip() != "" else default
            except (TypeError, ValueError):
                return default

        return cls(
            db_path=db_path,
            token=token,
            heartbeat_ttl=int(os.environ.get("TASK_CENTER_HEARTBEAT_TTL", "180")),
            stale_started_hours=float(os.environ.get("TASK_CENTER_STALE_HOURS", "4")),
            review_aging_hours=float(os.environ.get("TASK_CENTER_REVIEW_AGING_HOURS", "8")),
            cors_origins=origins,
            sse_capacity=max(1, int(os.environ.get("TASK_CENTER_SSE_CAPACITY", "1000"))),
            sse_replay_limit=max(1, int(os.environ.get("TASK_CENTER_SSE_REPLAY_LIMIT", "500"))),
            readyz_max_inflight=max(1, int(os.environ.get("TASK_CENTER_READYZ_MAX_INFLIGHT", "64"))),
            readyz_db_timeout=max(0.05, float(os.environ.get("TASK_CENTER_READYZ_DB_TIMEOUT", "0.35"))),
            hub_sync_url=_hub_str("TASK_CENTER_HUB_URL", "url").rstrip("/"),
            hub_sync_token=_hub_str("TASK_CENTER_HUB_TOKEN", "token"),
            hub_sync_basic=_hub_str("TASK_CENTER_HUB_BASIC", "basic"),
            hub_sync_actor=_hub_str("TASK_CENTER_HUB_ACTOR", "actor", "W1") or "W1",
            hub_sync_interval=max(0.0, _hub_float("TASK_CENTER_HUB_SYNC_INTERVAL", "interval_s", 0.0)),
            runtime_dir=(os.environ.get("TASK_CENTER_RUNTIME_DIR", "").strip()
                         or str(_default_runtime_dir())),
            trigger_upstream=os.environ.get("TASK_CENTER_TRIGGER_UPSTREAM", "http://127.0.0.1:18891").strip(),
        )
