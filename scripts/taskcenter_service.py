"""任务中心常驻看护进程（仅标准库，用于 W3 / tccloud 等无人值守机器）。

职责（P-84 / A6 更新）：
  - 单实例互斥（127.0.0.1:8911 本地锁端口）；
  - 以子进程方式启动 uvicorn（taskcenter.app:create_app --factory），输出追加到 logs/taskcenter.log；
  - 每 10 秒探测就绪探针 http://127.0.0.1:8900/readyz（旧版后端没有该路由时回退 /api/v1/health）：
    子进程退出，或连续 3 次探测失败即准备重启；
  - 重启前做排空预检：等待 /readyz 显示 ready=true 且 checks.inflight==0（最长 TASK_CENTER_DRAIN_TIMEOUT 秒，
    默认 20s），再终止子进程；失败原因按 /readyz 的 failing 列表或连接错误分型写入 logs/service.log；
  - 自身异常不退出，写 logs/service.log 后继续循环。

用法（在项目根目录）：
  python scripts/taskcenter_service.py
环境变量：同 taskcenter.config（TASK_CENTER_DB/TOKEN/PORT 等），此处固定监听 127.0.0.1。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR = PROJECT_ROOT / "logs"
HOST = "127.0.0.1"
PORT = int(os.environ.get("TASK_CENTER_PORT", "8900"))
LOCK_PORT = int(os.environ.get("TASK_CENTER_LOCK_PORT", "8911"))
READY_URL = f"http://{HOST}:{PORT}/readyz"
HEALTH_URL = f"http://{HOST}:{PORT}/api/v1/health"
PROBE_INTERVAL = 10.0
FAIL_THRESHOLD = 3
DRAIN_TIMEOUT = float(os.environ.get("TASK_CENTER_DRAIN_TIMEOUT", "20"))


def _log(msg: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        line = "%s %s\n" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
        with open(LOG_DIR / "service.log", "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def _probe() -> tuple[bool, dict]:
    """返回 (是否就绪, 诊断信息)。优先 /readyz；404 时回退旧版 /api/v1/health。"""
    try:
        with urllib.request.urlopen(READY_URL, timeout=3) as r:
            raw = r.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except Exception:
                body = {}
        ready = bool(body.get("ready")) and r.status == 200
        return ready, body
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        try:
            body = json.loads(raw)
        except Exception:
            body = {}
        if exc.code == 404:
            return _probe_health()
        if exc.code == 503 and isinstance(body, dict):
            return False, body
        return False, {"error": f"http_{exc.code}", "detail": raw[:160]}
    except Exception as exc:  # 连接失败 / 超时
        return False, {"error": "connection_failed", "detail": repr(exc)[:160]}


def _probe_health() -> tuple[bool, dict]:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=3) as r:
            return r.status == 200, {"fallback": "health", "status": r.status}
    except Exception as exc:
        return False, {"error": "connection_failed", "detail": repr(exc)[:160]}


def _reason(info: dict) -> str:
    if not isinstance(info, dict):
        return str(info)[:160]
    if info.get("failing"):
        return "failing=" + ",".join(str(x) for x in info["failing"])
    if info.get("error"):
        return f"{info.get('error')} {str(info.get('detail') or '')}".strip()
    return json.dumps(info, ensure_ascii=False)[:160]


def _drain() -> tuple[bool, str]:
    """排空预检：等 /readyz 就绪且在途请求归零；返回 (是否已排空, 说明)。"""
    deadline = time.monotonic() + max(0.0, DRAIN_TIMEOUT)
    last = "unknown"
    while True:
        ok, info = _probe()
        if ok:
            checks = info.get("checks") or {}
            inflight = int(checks.get("inflight") or 0)
            if inflight <= 0:
                return True, "drained(inflight=0)"
            last = f"inflight={inflight}"
        else:
            last = _reason(info)
            if info.get("error") == "connection_failed":
                return True, "drained(unresponsive)"
        if time.monotonic() >= deadline:
            return False, f"timeout({DRAIN_TIMEOUT:g}s, last={last})"
        time.sleep(1.0)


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

    _log("看护启动 pid=%d port=%d python=%s（探针 /readyz，排空预检 %gs）" % (os.getpid(), PORT, sys.executable, DRAIN_TIMEOUT))
    child: subprocess.Popen | None = None
    while True:
        try:
            if child is None or child.poll() is not None:
                if child is not None:
                    _log("子进程已退出 rc=%s，重新启动" % child.returncode)
                # 若端口上已有就绪实例（例如手工启动），先等待接管机会，不重复拉起
                ok, info = _probe()
                if not ok:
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
                ok, info = _probe()
                if ok:
                    fails = 0
                    continue
                fails += 1
                _log("就绪探测失败 %d/%d：%s" % (fails, FAIL_THRESHOLD, _reason(info)))
                if fails >= FAIL_THRESHOLD:
                    drained, detail = _drain()
                    _log(("重启前排空完成：%s" if drained else "重启前排空超时，按失败分型强制重启：%s") % detail)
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
