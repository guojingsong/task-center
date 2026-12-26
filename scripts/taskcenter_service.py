"""任务中心常驻看护进程（仅标准库，用于 W3 / tccloud 等无人值守机器）。

职责：
  - 单实例互斥（127.0.0.1:8911 本地锁端口）；
  - 以子进程方式启动 uvicorn（taskcenter.app:create_app --factory），输出追加到 logs/taskcenter.log；
  - 每 10 秒探测 http://127.0.0.1:8900/api/v1/health：子进程退出或连续 3 次探测失败即重启；
  - 自身异常不退出，写 logs/service.log 后继续循环。

用法（在项目根目录）：
  python scripts/taskcenter_service.py
环境变量：同 taskcenter.config（TASK_CENTER_DB/TOKEN/PORT 等），此处固定监听 127.0.0.1。
"""
from __future__ import annotations

import datetime as dt
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR = PROJECT_ROOT / "logs"
HOST = "127.0.0.1"
PORT = int(os.environ.get("TASK_CENTER_PORT", "8900"))
LOCK_PORT = int(os.environ.get("TASK_CENTER_LOCK_PORT", "8911"))
HEALTH_URL = f"http://{HOST}:{PORT}/api/v1/health"
PROBE_INTERVAL = 10.0
FAIL_THRESHOLD = 3


def _log(msg: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        line = "%s %s\n" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
        with open(LOG_DIR / "service.log", "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def _healthy() -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def _spawn() -> subprocess.Popen:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.setdefault("TASK_CENTER_DB", str(DATA_DIR / "taskcenter.db"))
    env.setdefault("PYTHONUNBUFFERED", "1")
    logf = open(LOG_DIR / "taskcenter.log", "ab")
    cmd = [
        sys.executable, "-m", "uvicorn", "taskcenter.app:create_app",
        "--factory", "--app-dir", str(BACKEND_DIR),
        "--host", HOST, "--port", str(PORT), "--ws", "none", "--log-level", "info",
    ]
    return subprocess.Popen(cmd, cwd=str(PROJECT_ROOT), env=env, stdout=logf, stderr=subprocess.STDOUT)


def main() -> int:
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lock.bind((HOST, LOCK_PORT))
        lock.listen(1)
    except OSError:
        _log("已有看护实例在运行（锁端口 %d 被占用），本进程退出" % LOCK_PORT)
        return 0

    _log("看护启动 pid=%d port=%d python=%s" % (os.getpid(), PORT, sys.executable))
    child: subprocess.Popen | None = None
    while True:
        try:
            if child is None or child.poll() is not None:
                if child is not None:
                    _log("子进程已退出 rc=%s，重新启动" % child.returncode)
                # 若端口上已有健康实例（例如手工启动），先等待接管机会，不重复拉起
                if not _healthy():
                    child = _spawn()
                    _log("已启动 uvicorn 子进程 pid=%d" % child.pid)
                    time.sleep(3)
                else:
                    time.sleep(PROBE_INTERVAL)
                    continue
            fails = 0
            while True:
                time.sleep(PROBE_INTERVAL)
                if child.poll() is not None:
                    break
                if _healthy():
                    fails = 0
                    continue
                fails += 1
                _log("健康探测失败 %d/%d" % (fails, FAIL_THRESHOLD))
                if fails >= FAIL_THRESHOLD:
                    _log("连续探测失败，终止子进程并重启")
                    try:
                        child.terminate()
                        child.wait(timeout=8)
                    except Exception:
                        try:
                            child.kill()
                        except Exception:
                            pass
                    break
        except Exception as e:  # 看护自身异常不退出
            _log("看护循环异常：%r，5 秒后继续" % (e,))
            time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())
