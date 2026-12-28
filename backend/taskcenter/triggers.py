"""触发调用（Trigger）：把「点一下直接调用 AI」接进任务中心。

链路
  任务中心（W3 8900） --HTTP--> TTT 触发台（127.0.0.1:8911；W3 侧经 ssh -R 映射为 127.0.0.1:18891）
      --trigger.py（UIA 注入 WorkBuddy 新会话 / 坐标注入马维斯）--> 目标 AI 开跑

配置
  TASK_CENTER_TRIGGER_UPSTREAM（默认 http://127.0.0.1:18891）；置空则本页只读不可用。
说明
  - 触发动作与审计在 TTT（_runtime/hub/trigger_log.jsonl）；本模块只做校验、转发与转发结果透传。
  - 仅 Owner / W1 可发起（见 app.py）。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from . import domain as D
from . import service as S
from .config import Settings

PRESETS: list[dict[str, str]] = [
    {"id": "w1_patrol", "label": "W1 立即巡检", "target": "wb",
     "desc": "新建 WorkBuddy 会话，执行 _runtime/plan/W1-值守巡检.md"},
    {"id": "w1_events", "label": "W1 事件巡检", "target": "wb",
     "desc": "入账 / 验收分派 / 异常记录（事件语义）"},
    {"id": "m1", "label": "mavis-1 取件一轮", "target": "marvis",
     "desc": "按 _runtime/dispatch/INTEL-M1.md 跑一轮（无活只读退出）"},
    {"id": "m2", "label": "mavis-2 取件一轮", "target": "marvis",
     "desc": "按 _runtime/dispatch/INTEL-M2.md 跑一轮（无活只读退出）"},
    {"id": "m3", "label": "mavis-3 取件一轮", "target": "marvis",
     "desc": "按 _runtime/dispatch/INTEL-M3.md 跑一轮（无活只读退出）"},
    {"id": "m4", "label": "mavis-4 取件一轮（云电脑）", "target": "mobile",
     "desc": "经共享盘队列触发移动云电脑 M4：按 _runtime/dispatch/INTEL-M4.md 跑一轮"},
    {"id": "m5", "label": "mavis-5 取件一轮（云电脑）", "target": "mobile",
     "desc": "经共享盘队列触发移动云电脑 M5：按 _runtime/dispatch/INTEL-M5.md 跑一轮"},
    {"id": "m6", "label": "mavis-6 取件一轮（云电脑）", "target": "mobile",
     "desc": "经共享盘队列触发移动云电脑 M6：按 _runtime/dispatch/INTEL-M6.md 跑一轮"},
    {"id": "selftest", "label": "自检（回 CTRL-OK）", "target": "wb",
     "desc": "链路自检，不碰业务、不读写文件"},
]
_PRESET_IDS = {p["id"] for p in PRESETS}
_TARGETS = ("wb", "marvis")


def _base(settings: Settings) -> str:
    return (settings.trigger_upstream or "").strip().rstrip("/")


def _call(settings: Settings, method: str, path: str, payload: dict | None = None,
          timeout: float = 120.0) -> Any:
    base = _base(settings)
    if not base:
        raise S.AppError_("trigger_unavailable", "未配置触发上游（TASK_CENTER_TRIGGER_UPSTREAM），触发不可用", 503)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise S.AppError_("trigger_upstream_http", "触发上游返回 %s：%s" % (exc.code, detail), 502)
    except Exception as exc:
        raise S.AppError_("trigger_upstream_unreachable", "触发上游不可达（%s）：%s" % (base, exc), 503)
    try:
        return json.loads(raw)
    except Exception:
        raise S.AppError_("trigger_bad_response", "触发上游响应非 JSON：%s" % raw[:200], 502)


def presets(settings: Settings) -> dict[str, Any]:
    """可用预设 + 上游健康状态（只读）。"""
    available = False
    try:
        h = _call(settings, "GET", "/api/health", timeout=4)
        available = bool(h.get("ok"))
    except D.AppError:
        available = False
    return {
        "presets": PRESETS,
        "targets": [
            {"value": "wb", "label": "WorkBuddy（W1，自动切 DeepSeek-V4.1-Flash）"},
            {"value": "marvis", "label": "马维斯（当前对话窗）"},
        ],
        "upstream": _base(settings),
        "available": available,
    }


def run(settings: Settings, actor_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """执行一个预设或自定义触发（仅 Owner 调用；app 层已鉴权）。"""
    preset = (payload.get("preset") or "").strip()
    target = (payload.get("target") or "wb").strip()
    text = (payload.get("text") or "").strip()
    if preset and preset != "custom":
        if preset not in _PRESET_IDS:
            raise S.AppError_("invalid_preset", "未知触发预设：%s" % preset, 422)
        body: dict[str, Any] = {"preset": preset}
    else:
        if target not in _TARGETS:
            raise S.AppError_("invalid_target", "target 只能是 wb / marvis", 422)
        if not text:
            raise S.AppError_("invalid_text", "自定义触发需要 text", 422)
        if len(text) > 4000:
            raise S.AppError_("text_too_long", "text 过长（上限 4000 字符）", 422)
        body = {"preset": "custom", "target": target, "text": text}
    if payload.get("wb_model"):
        body["wb_model"] = str(payload["wb_model"])
    res = _call(settings, "POST", "/api/trigger", body, timeout=150)
    if isinstance(res, dict):
        res["requested_by"] = actor_id
        res["preset"] = preset or "custom"
    return res


def recent(settings: Settings) -> dict[str, Any]:
    """最近触发记录（代理 TTT 触发审计；上游不可用时返回空表 + warning）。"""
    try:
        return _call(settings, "GET", "/api/recent", timeout=10)
    except D.AppError as exc:
        return {"items": [], "warning": exc.message}


def timers(settings: Settings) -> dict[str, Any]:
    """本机 WorkBuddy 定时任务列表（代理 TTT 触发台 /api/timers；只读）。"""
    try:
        return _call(settings, "GET", "/api/timers", timeout=10)
    except D.AppError as exc:
        return {"available": False, "reason": exc.message, "timers": []}


def set_timers(settings: Settings, actor_id: str, action: str, ids: list[str] | None = None) -> dict[str, Any]:
    """启停本机 WorkBuddy 自动化（pause/resume/pause_all/resume_all）；写操作，调用方须已鉴权 Owner。"""
    if action not in ("pause", "resume", "pause_all", "resume_all"):
        raise S.AppError_("invalid_action", "action 只能是 pause / resume / pause_all / resume_all", 422)
    res = _call(settings, "POST", "/api/timers", {"action": action, "ids": [str(x) for x in (ids or [])]}, timeout=30)
    if isinstance(res, dict):
        res["requested_by"] = actor_id
    return res


def marvis_timers(settings: Settings) -> dict[str, Any]:
    """马维斯定时任务列表（代理 TTT 触发台 /api/marvis/timers；读 schedules/*.yaml，只读）。"""
    try:
        return _call(settings, "GET", "/api/marvis/timers", timeout=10)
    except D.AppError as exc:
        return {"available": False, "reason": exc.message, "timers": []}


def set_marvis_timers(settings: Settings, actor_id: str, action: str, ids: list[str] | None = None) -> dict[str, Any]:
    """启停马维斯定时（改 schedules/*.yaml 的 status 1/0）；写操作，调用方须已鉴权 Owner。"""
    if action not in ("pause", "resume", "pause_all", "resume_all"):
        raise S.AppError_("invalid_action", "action 只能是 pause / resume / pause_all / resume_all", 422)
    res = _call(settings, "POST", "/api/marvis/timers", {"action": action, "ids": [str(x) for x in (ids or [])]}, timeout=30)
    if isinstance(res, dict):
        res["requested_by"] = actor_id
    return res
