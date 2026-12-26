"""任务中心启动脚本。

用法：
    python scripts/start.py [--host 127.0.0.1] [--port 8900] [--reload]

环境变量（均可选）：
    TASK_CENTER_DB       SQLite 文件路径（默认 projects/task-center/data/taskcenter.db）
    TASK_CENTER_TOKEN    API 令牌；留空表示本机免鉴权
    TASK_CENTER_PORT     端口（--port 优先）
    TASK_CENTER_CORS     允许的跨域来源，逗号分隔
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main() -> int:
    parser = argparse.ArgumentParser(description="启动 V2 任务中心（后端 + 已构建前端）")
    parser.add_argument("--host", default=os.environ.get("TASK_CENTER_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TASK_CENTER_PORT", "8900")))
    parser.add_argument("--reload", action="store_true", help="开发模式热重载")
    args = parser.parse_args()

    import uvicorn

    from taskcenter.config import Settings
    from taskcenter.db import Database

    settings = Settings.from_env()
    db_file = Path(settings.db_path)
    db_file.parent.mkdir(parents=True, exist_ok=True)

    # 启动前只做一次轻量结构确认；已有库不会被重置（Database 构造即建表）
    Database(settings.db_path)

    if args.reload:
        # 工厂字符串导入要求 backend 在 sys.path 中，由本进程保证
        uvicorn.run(
            "taskcenter.app:_default_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=True,
            reload_dirs=[str(BACKEND_DIR)],
        )
    else:
        from taskcenter.app import create_app

        uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
