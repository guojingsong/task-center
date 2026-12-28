"""FastAPI 应用：REST 接口 + SSE 实时流 + 前端静态托管。

启动：uvicorn taskcenter.app:create_app --factory --app-dir backend --port 8900
或：python scripts/start.py
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, domain as D, executors as X, hub_sync as H, improvements as I, service as S, triggers as TR
from .broker import EventBroker
from .config import Settings
from .db import Database
from .schemas import (
    AgentRegister,
    CommentBody,
    HandoffBody,
    HeartbeatBody,
    GlobalRulesBody,
    HubSyncBody,
    ImprovementTaskBody,
    MachinePatch,
    MainlineCreate,
    MainlinePatch,
    MilestoneCreate,
    MilestonePatch,
    ProgressBody,
    PromptWriteBody,
    ReapBody,
    SubtaskCreate,
    SubtaskDone,
    SubtaskPatch,
    SlotPatch,
    SubtaskReopen,
    TaskCreate,
    TaskPatch,
    TimerActionBody,
    TransitionBody,
    TriggerBody,
)

HTTP_ERROR_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
}


def _actor(request: Request, body_actor: str | None) -> str | None:
    value = (request.headers.get("x-actor") or body_actor or "").strip()
    return value or None


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = Database(settings.db_path)
    X.ensure_seed(db)
    broker = EventBroker(capacity=settings.sse_capacity)
    # 导入器或上一次进程写入的事件不会经过本进程 publish；
    # 启动时把游标对齐到库内最大 seq，保证 hello 事件与增量轮询口径一致。
    with db.read() as _conn:
        _row = _conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()
        broker.last_seq = int(_row["m"] if _row else 0)

    # ------------------------------ V2 中枢同步（hub sync）后台循环与写后防抖 ------------------------------
    hub_log = logging.getLogger("taskcenter.hub_sync")
    bg_state: dict[str, Any] = {"task": None, "timer": None}

    async def _run_hub_sync(actor: str | None = None) -> dict[str, Any] | None:
        loop = asyncio.get_running_loop()

        def _publish(payload: dict[str, Any]) -> None:
            # 同步在 worker 线程执行：把事件发布调回事件循环线程（asyncio.Queue 非线程安全）
            loop.call_soon_threadsafe(broker.publish, payload)

        try:
            return await asyncio.to_thread(H.sync, db, broker, settings, actor, publish=_publish)
        except Exception as exc:  # 后台同步失败不致命（下一周期重试）；手动接口仍走异常处理
            hub_log.warning("hub sync failed: %s", exc)
            return None

    async def _hub_sync_loop() -> None:
        interval = max(5.0, float(settings.hub_sync_interval or 0.0))
        while True:
            await asyncio.sleep(interval)
            if not (settings.hub_sync_url or "").strip():
                continue
            await _run_hub_sync(None)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        bg = None
        if (settings.hub_sync_url or "").strip() and float(settings.hub_sync_interval or 0.0) > 0:
            bg = asyncio.create_task(_hub_sync_loop())
        try:
            yield
        finally:
            if bg is not None:
                bg.cancel()
                try:
                    await bg
                except BaseException:  # noqa: BLE001 - 关闭时吞掉取消/收尾异常
                    pass

    def _schedule_hub_sync() -> None:
        """写操作成功后 1.5s 防抖触发一次同步（合并短时间内的连续写）。"""
        if not (settings.hub_sync_url or "").strip():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        def _fire() -> None:
            bg_state["timer"] = None
            task = bg_state.get("task")
            if task is not None and not task.done():
                return
            bg_state["task"] = loop.create_task(_run_hub_sync(None))

        timer = bg_state.get("timer")
        if timer is not None:
            timer.cancel()
        bg_state["timer"] = loop.call_later(1.5, _fire)

    app = FastAPI(
        title="V2 任务中心 API（Task Center）",
        description=(
            "主线 → 里程碑 → 任务 → 验收项 四级任务树；状态机驱动的流转；"
            "执行 AI 通过 REST 实时上报，看板经 SSE 实时刷新。\n\n"
            "写操作需带 `X-Actor` 请求头（或 body.actor），取值来自已登记执行体；"
            "若服务端配置了 `TASK_CENTER_TOKEN`，还需 `X-TC-Token: <token>`（或 `Authorization: Bearer <token>`）。\n\n"
            "V2 中枢对齐：`GET|POST /api/v1/hub/sync`（与 V2 任务中枢 schema v2 双向增量同步，配置见 data/hub_sync.json）。"
        ),
        version=__version__,
        lifespan=_lifespan,
        # 自建 Swagger 页面：openapi.json 用相对地址，挂在 V2 网关 /p/taskcenter/ 子路径下也能加载
        docs_url=None,
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )

    @app.get("/api/docs", include_in_schema=False)
    async def swagger_docs() -> Any:
        return get_swagger_ui_html(openapi_url="openapi.json", title="V2 任务中心 API 文档")
    app.state.settings = settings
    app.state.db = db
    app.state.broker = broker

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------ 双探针（P-84 / A6） ------------------------------
    started_monotonic = time.monotonic()
    inflight = 0
    inflight_peak = 0
    probe_paths = {"/healthz", "/readyz", "/api/v1/health"}

    @app.middleware("http")
    async def _inflight_mw(request: Request, call_next: Any) -> Any:
        nonlocal inflight, inflight_peak
        if request.url.path in probe_paths:
            return await call_next(request)
        inflight += 1
        if inflight > inflight_peak:
            inflight_peak = inflight
        try:
            response = await call_next(request)
        finally:
            inflight -= 1
        # 写操作成功后防抖触发 V2 中枢同步（新建/流转/修改尽快回写中枢；同步自身与只读请求不触发）
        path = request.url.path
        if (
            request.method in ("POST", "PATCH", "PUT", "DELETE")
            and path.startswith("/api/v1/")
            and not path.startswith("/api/v1/hub/sync")
            and response.status_code < 400
        ):
            _schedule_hub_sync()
        return response

    def _db_writable() -> tuple[bool, str]:
        """尝试 BEGIN IMMEDIATE 立即回滚：拿不到写锁（有长写事务在途）即判 db_writable=false。"""
        try:
            conn = sqlite3.connect(settings.db_path, timeout=max(0.05, float(settings.readyz_db_timeout)))
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.rollback()
            finally:
                conn.close()
            return True, ""
        except sqlite3.Error as exc:
            return False, str(exc)

    @app.get("/healthz", summary="存活探针（liveness）：进程可响应即 200，不触碰数据库")
    async def healthz() -> dict[str, Any]:
        return {
            "ok": True,
            "live": True,
            "service": "v2-task-center",
            "version": __version__,
            "pid": os.getpid(),
            "uptime_s": round(time.monotonic() - started_monotonic, 1),
            "time": S.now_iso(),
        }

    @app.get("/readyz", summary="就绪探针（readiness）：库可写、broker 就绪、在途请求数；未就绪返回 503")
    async def readyz() -> JSONResponse:
        db_ok, db_err = _db_writable()
        broker_ok = broker is not None and broker.capacity > 0
        core_ok = bool(db_ok and broker_ok)
        failing: list[str] = []
        if not db_ok:
            failing.append("db_writable")
        if not broker_ok:
            failing.append("broker")
        if inflight > settings.readyz_max_inflight:
            failing.append("inflight_saturated")
        ready = core_ok and not failing
        body = {
            "ready": ready,
            "coreReady": core_ok,
            "failing": failing,
            "checks": {
                "db_writable": db_ok,
                "db_error": db_err or None,
                "broker": broker_ok,
                "inflight": inflight,
                "inflight_peak": inflight_peak,
                "inflight_limit": settings.readyz_max_inflight,
                "sse_subscribers": broker.subscriber_count,
                "last_seq": broker.last_seq,
            },
            "service": "v2-task-center",
            "version": __version__,
            "uptime_s": round(time.monotonic() - started_monotonic, 1),
            "time": S.now_iso(),
        }
        return JSONResponse(body, status_code=200 if ready else 503)

    # ------------------------------ 异常处理 ------------------------------
    @app.exception_handler(D.AppError)
    async def _app_error(_: Request, exc: D.AppError) -> JSONResponse:
        payload: dict[str, Any] = {"error": exc.code, "message": exc.message}
        if exc.detail is not None:
            payload["detail"] = exc.detail
        return JSONResponse(payload, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        errs = []
        for e in exc.errors():
            loc = ".".join(str(x) for x in e.get("loc", []) if x != "body")
            errs.append({"field": loc, "message": e.get("msg", "")})
        first = errs[0] if errs else {"field": "", "message": "参数校验失败"}
        msg = f"{first['field']}: {first['message']}" if first["field"] else first["message"]
        return JSONResponse({"error": "validation_error", "message": msg, "details": errs}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "请求失败"
        code = HTTP_ERROR_CODES.get(exc.status_code, "http_error")
        if exc.status_code == 404:
            code, detail = "not_found", detail or "资源不存在"
        return JSONResponse({"error": code, "message": detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    # ------------------------------ 认证 ------------------------------
    async def require_token(request: Request, token: str | None = Query(default=None)) -> None:
        if not settings.token:
            return
        if request.url.path == "/api/v1/health":
            return
        header = request.headers.get("authorization", "")
        supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not supplied:
            # X-TC-Token：专用于经 V2 公网网关转发（网关只允许 Authorization: Basic，不能占用）
            supplied = (
                request.headers.get("x-tc-token", "").strip()
                or request.headers.get("x-hub-token", "").strip()
                or (token or "").strip()
            )
        if supplied != settings.token:
            raise HTTPException(status_code=401, detail="缺少或错误的访问令牌（X-TC-Token 或 Authorization: Bearer <token>）", headers={"WWW-Authenticate": "Bearer"})

    router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])

    # ------------------------------ 基础读接口 ------------------------------
    @router.get("/health", summary="健康检查")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "v2-task-center",
            "version": __version__,
            "time": S.now_iso(),
            "db": settings.db_path,
            "auth_required": bool(settings.token),
            "sse_subscribers": broker.subscriber_count,
            "sse_capacity": broker.capacity,
            "sse_overflow_total": broker.overflow_total,
            "sse_replay_limit": settings.sse_replay_limit,
            "last_seq": broker.last_seq,
        }

    @router.get("/meta", summary="元信息：状态、优先级、状态机、角色、事件类型")
    async def meta() -> dict[str, Any]:
        return S.get_meta(settings)

    @router.get("/tree", summary="任务树：主线 → 里程碑 → 任务 → 验收项")
    async def tree(
        status: str | None = None,
        assignee: str | None = None,
        mainline: str | None = None,
        category: str | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        return S.get_tree(db, status=status, assignee=assignee, mainline_id=mainline, q=q, category=category)

    @router.get("/summary", summary="总览：状态计数、完成率、执行体在线数、风险项")
    async def summary() -> dict[str, Any]:
        return S.summary(db, settings)

    @router.get("/events", summary="全局事件流（增量轮询，亦作为 SSE 的降级通道）")
    async def events(
        after_seq: int = 0,
        limit: int = 100,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        return S.list_events(db, after_seq=after_seq, limit=limit, task_id=task_id)

    @router.get("/stream", summary="SSE 实时事件流（text/event-stream；支持 Last-Event-ID 续传）")
    async def stream(request: Request, last_event_id: str | None = Query(default=None)) -> StreamingResponse:
        # 续传游标：优先标准请求头 Last-Event-ID（浏览器 EventSource 自动重连会带），其次查询参数
        raw_resume = (request.headers.get("last-event-id") or last_event_id or "").strip()
        resume_from = int(raw_resume) if raw_resume.isdigit() else None

        async def gen():
            # 先订阅再回放：订阅之后的发布进队列，回放读取库内历史，二者按 seq 去重合并
            sub = broker.subscribe()
            try:
                yield "retry: 3000\n\n"
                high_water = 0
                if resume_from is not None:
                    replay = S.replay_events(db, resume_from, settings.sse_replay_limit)
                    replayed = 0
                    if replay["truncated"]:
                        # 积压超出回放上限：不做回放，直接告知溢出，由客户端全量刷新
                        payload = {"seq": broker.last_seq, "since": resume_from, "limit": replay["limit"], "reason": "replay_truncated"}
                        yield EventBroker.encode_control("overflow", payload)
                    else:
                        for ev in replay["events"]:
                            yield EventBroker.encode_event(ev)
                            high_water = max(high_water, int(ev["seq"]))
                            replayed += 1
                    yield EventBroker.encode_control("hello", {"seq": max(high_water, broker.last_seq), "replayed": replayed, "ts": S.now_iso()})
                else:
                    yield EventBroker.encode_control("hello", {"seq": broker.last_seq, "replayed": 0, "ts": S.now_iso()})
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(sub.queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    seq = item.get("seq")
                    if seq is not None and seq <= high_water:
                        continue  # 回放期间已发送过，去重
                    yield item["frame"]
                    if isinstance(seq, int) and seq > high_water:
                        high_water = seq
                    if item.get("kind") == "overflow":
                        break  # 队列溢出：已下发 overflow 事件，显式断开该订阅者
            except asyncio.CancelledError:
                raise
            finally:
                broker.unsubscribe(sub)

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
                "Connection": "keep-alive",
            },
        )

    # ------------------------------ 任务 ------------------------------
    @router.get("/next", summary="下一任务：确定性选择（优先级 → 依赖数 → 编号）与并行资格")
    async def next_task(agent: str | None = None) -> dict[str, Any]:
        return S.get_next_task(db, agent_id=agent)

    # ------------------------------ AI 知识改进点 ------------------------------
    @router.get("/improvements", summary="AI 知识改进点：来自 meta/patterns 模式卡的可借鉴做法、采纳状态与关联任务")
    async def improvements_list(status: str | None = None, group: str | None = None, q: str | None = None) -> dict[str, Any]:
        return I.get_improvements(db, status=status, group=group, q=q)

    @router.get("/improvements/{improvement_id}", summary="单个改进点（含模式卡元信息与关联任务）")
    async def improvement_detail(improvement_id: str) -> dict[str, Any]:
        return I.get_improvement(db, improvement_id)

    @router.post("/improvements/{improvement_id}/task", summary="把改进点转为任务中心任务（幂等：已关联则返回既有任务）")
    async def improvement_to_task(improvement_id: str, request: Request, body: ImprovementTaskBody | None = None) -> Any:
        payload = body.model_dump(exclude_unset=True) if body else {}
        actor = _actor(request, payload.pop("actor", None))
        result = I.create_task_for_improvement(db, broker, actor, improvement_id, **payload)
        return JSONResponse(result, status_code=201 if result["created"] else 200)

    # ------------------------------ V2 中枢对齐（hub sync） ------------------------------
    @router.get("/hub/sync", summary="V2 中枢对齐状态：是否配置（不暴露令牌）、对齐链接数、上次同步摘要")
    async def hub_sync_status() -> dict[str, Any]:
        return H.status(db, settings)

    @router.post("/hub/sync", summary="立即执行 V2 任务中枢双向对齐（仅 Owner：拉取中枢任务/状态/事件/验收，并回写本地新建/修改）")
    async def hub_sync_now(request: Request, body: HubSyncBody | None = None) -> dict[str, Any]:
        payload = body.model_dump() if body else {}
        actor_id = _actor(request, payload.get("actor"))
        with db.read() as conn:
            actor = S._require_actor(conn, actor_id)
            S._require_owner(actor, "触发 V2 中枢同步")
        if not (settings.hub_sync_url or "").strip():
            raise S.AppError_("hub_not_configured", "未配置 V2 中枢地址（环境变量 TASK_CENTER_HUB_URL 或 data/hub_sync.json 的 url）", 409)
        loop = asyncio.get_running_loop()

        def _publish(payload_ev: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(broker.publish, payload_ev)

        return await asyncio.to_thread(H.sync, db, broker, settings, actor["id"], publish=_publish)

    @router.get("/tasks", summary="任务平铺列表（支持筛选与分页）")
    async def list_tasks(
        status: str | None = None,
        assignee: str | None = None,
        mainline: str | None = None,
        milestone: str | None = None,
        category: str | None = None,
        q: str | None = None,
        limit: int = Query(default=200, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        return S.list_tasks(db, status=status, assignee=assignee, mainline_id=mainline, milestone_id=milestone, q=q, category=category, limit=limit, offset=offset)

    @router.post("/tasks", status_code=201, summary="新建任务（可同时给出验收项）")
    async def create_task(request: Request, body: TaskCreate) -> dict[str, Any]:
        data = body.model_dump()
        actor = _actor(request, data.pop("actor", None))
        data["subtasks"] = [s.model_dump() for s in body.subtasks]
        return S.create_task(db, broker, actor, **data)

    @router.get("/tasks/{task_id}", summary="任务详情（验收项、依赖、事件时间线）")
    async def get_task(task_id: str) -> dict[str, Any]:
        return S.get_task_detail(db, task_id)

    @router.patch("/tasks/{task_id}", summary="修改任务定义（仅主控 / Owner）")
    async def patch_task(task_id: str, request: Request, body: TaskPatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor = _actor(request, patch.pop("actor", None))
        return S.update_task(db, broker, actor, task_id, patch)

    @router.post("/tasks/{task_id}/transition", summary="状态流转（唯一改状态的入口；支持 expected_version 乐观锁与 idempotency_key 幂等键）")
    async def transition(task_id: str, request: Request, body: TransitionBody) -> dict[str, Any]:
        return S.transition_task(
            db, broker, task_id, to=body.to, actor_id=_actor(request, body.actor), note=body.note, reason=body.reason, ref=body.ref,
            expected_version=body.expected_version, idempotency_key=body.idempotency_key,
        )

    @router.post("/tasks/{task_id}/progress", summary="上报进度（执行体；可附带 usage 用量）")
    async def progress(task_id: str, request: Request, body: ProgressBody) -> dict[str, Any]:
        return S.progress_task(
            db, broker, task_id, actor_id=_actor(request, body.actor), percent=body.percent, message=body.message, usage=body.usage
        )

    @router.post("/tasks/{task_id}/comment", summary="追加评论（kind=comment 普通评论 / kind=ruling 裁定）")
    async def comment(task_id: str, request: Request, body: CommentBody) -> dict[str, Any]:
        return S.comment_task(db, broker, task_id, actor_id=_actor(request, body.actor), message=body.message, kind=body.kind)

    @router.post("/tasks/{task_id}/handoff", summary="控制权转移（记录 task.handed_off：from→to / 原因 / 目标可达性；目标离线只告警不阻止）")
    async def handoff(task_id: str, request: Request, body: HandoffBody) -> dict[str, Any]:
        return S.handoff_task(
            db, broker, task_id, actor_id=_actor(request, body.actor), to=body.to, reason=body.reason, note=body.note, settings=settings
        )

    @router.post("/tasks/{task_id}/reap", summary="显式回收任务（Owner）：释放离线负责人的占卡，幂等且留痕")
    async def reap(task_id: str, request: Request, body: ReapBody | None = None) -> dict[str, Any]:
        payload = body.model_dump() if body else {}
        return S.reap_task(
            db, broker, task_id, actor_id=_actor(request, payload.get("actor")), reason=payload.get("reason") or "",
            force=bool(payload.get("force")), settings=settings,
        )

    @router.get("/tasks/{task_id}/events", summary="任务事件时间线")
    async def task_events(task_id: str, limit: int = Query(default=200, ge=1, le=500)) -> dict[str, Any]:
        return S.get_task_events(db, task_id, limit=limit)

    # ------------------------------ 验收项（子任务） ------------------------------
    @router.post("/tasks/{task_id}/subtasks", status_code=201, summary="新增验收项")
    async def add_subtask(task_id: str, request: Request, body: SubtaskCreate) -> dict[str, Any]:
        return S.add_subtask(db, broker, task_id, actor_id=_actor(request, body.actor), title=body.title, description=body.description)

    @router.patch("/subtasks/{subtask_id}", summary="修改验收项")
    async def patch_subtask(subtask_id: str, request: Request, body: SubtaskPatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor = _actor(request, patch.pop("actor", None))
        return S.update_subtask(db, broker, subtask_id, actor_id=actor, title=patch.get("title"), description=patch.get("description"))

    @router.delete("/subtasks/{subtask_id}", summary="删除验收项")
    async def remove_subtask(subtask_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request, None)
        return S.delete_subtask(db, broker, subtask_id, actor_id=actor)

    @router.post("/subtasks/{subtask_id}/complete", summary="完成验收项（证据 evidence 必填项于 submit 时校验；可附 tests:{cmd,exit_code}，非 0 退出码拒绝记账）")
    async def complete_subtask(subtask_id: str, request: Request, body: SubtaskDone) -> dict[str, Any]:
        return S.set_subtask_done(db, broker, subtask_id, actor_id=_actor(request, body.actor), done=True, evidence=body.evidence, note=body.note, tests=body.tests)

    @router.post("/subtasks/{subtask_id}/reopen", summary="重开验收项")
    async def reopen_subtask(subtask_id: str, request: Request, body: SubtaskReopen) -> dict[str, Any]:
        return S.set_subtask_done(db, broker, subtask_id, actor_id=_actor(request, body.actor), done=False, note=body.note)

    # ------------------------------ 主线 / 里程碑 ------------------------------
    @router.post("/mainlines", status_code=201, summary="新建主线（主控 / Owner）")
    async def create_mainline(request: Request, body: MainlineCreate) -> dict[str, Any]:
        data = body.model_dump()
        actor = _actor(request, data.pop("actor", None))
        return S.create_mainline(db, broker, actor, **data)

    @router.patch("/mainlines/{mainline_id}", summary="修改主线（主控 / Owner）")
    async def patch_mainline(mainline_id: str, request: Request, body: MainlinePatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor = _actor(request, patch.pop("actor", None))
        return S.update_mainline(db, broker, actor, mainline_id, **patch)

    @router.post("/milestones", status_code=201, summary="新建里程碑（主控 / Owner）")
    async def create_milestone(request: Request, body: MilestoneCreate) -> dict[str, Any]:
        data = body.model_dump()
        actor = _actor(request, data.pop("actor", None))
        return S.create_milestone(db, broker, actor, **data)

    @router.patch("/milestones/{milestone_id}", summary="修改里程碑（主控 / Owner）")
    async def patch_milestone(milestone_id: str, request: Request, body: MilestonePatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor = _actor(request, patch.pop("actor", None))
        return S.update_milestone(db, broker, actor, milestone_id, **patch)

    # ------------------------------ 执行体 ------------------------------
    @router.get("/agents", summary="执行体列表（含在线判定）")
    async def agents() -> dict[str, Any]:
        items = S.list_agents(db, settings)
        return {"generated_at": S.now_iso(), "heartbeat_ttl_s": settings.heartbeat_ttl, "online": sum(1 for a in items if a["online"]), "total": len(items), "items": items}

    @router.post("/agents", status_code=201, summary="登记 / 更新执行体（主控 / Owner）")
    async def register_agent(request: Request, body: AgentRegister) -> dict[str, Any]:
        data = body.model_dump()
        actor = _actor(request, data.pop("actor", None))
        return S.register_agent(db, broker, actor, **data)

    @router.post("/agents/{agent_id}/heartbeat", summary="执行体心跳（可同时上报当前任务）")
    async def agent_heartbeat(agent_id: str, request: Request, body: HeartbeatBody) -> dict[str, Any]:
        return S.heartbeat(
            db, broker, agent_id, actor_id=_actor(request, body.actor), status=body.status,
            current_task_id=body.current_task_id, note=body.note, settings=settings,
        )

    @router.get("/agents/{agent_id}/work", summary="执行体自助取活：当前 / 就绪 / 等待依赖")
    async def agent_work(agent_id: str) -> dict[str, Any]:
        return S.get_agent_work(db, agent_id, settings)

    # ------------------------------ 执行体规则管理（3 台机器 + 9 个槽位） ------------------------------
    def _require_owner_actor(request: Request, body_actor: str | None, what: str) -> str:
        actor_id = _actor(request, body_actor)
        with db.read() as conn:
            actor = S._require_actor(conn, actor_id)
        S._require_owner(actor, what)
        return actor_id

    @router.get("/executors", summary="执行体规则：3 台机器 + 9 个槽位设定、全局红线与提示词预览状态")
    async def executors_all() -> dict[str, Any]:
        return X.get_all(db, settings)

    @router.patch("/executors/machines/{machine_id}", summary="更新机器设定（路径 / 盘符 / 共享目录 / SSH / 外网 / GitHub 等；仅主控 / Owner）")
    async def executors_patch_machine(machine_id: str, request: Request, body: MachinePatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor_id = _require_owner_actor(request, patch.pop("actor", None), "维护执行体机器设定")
        return X.update_machine(db, actor_id, machine_id, patch)

    @router.patch("/executors/slots/{slot_id}", summary="更新槽位设定（名称 / 机器 / 调度节拍 / 职责 / 特点 / 提示词路径；仅主控 / Owner）")
    async def executors_patch_slot(slot_id: str, request: Request, body: SlotPatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor_id = _require_owner_actor(request, patch.pop("actor", None), "维护执行体槽位设定")
        return X.update_slot(db, actor_id, slot_id, patch)

    @router.put("/executors/global", summary="更新全局红线（写入所有槽位提示词；仅主控 / Owner）")
    async def executors_put_global(request: Request, body: GlobalRulesBody) -> dict[str, Any]:
        actor_id = _require_owner_actor(request, body.actor, "维护执行体全局红线")
        return X.set_global(db, actor_id, body.rules)

    @router.get("/executors/slots/{slot_id}/prompt", summary="预览按当前设定合成的槽位提示词（含与已托管版本的差异标记）")
    async def executors_prompt_preview(slot_id: str) -> dict[str, Any]:
        return X.prompt_preview(db, slot_id, settings)

    @router.post("/executors/slots/{slot_id}/prompt/write", summary="写入托管提示词：kind=prompt 写 <槽位>.md；kind=schedule 写 <槽位>-schedule.md（建立定时任务提示词）；落库 + 刷新 executor-rules.json（仅主控 / Owner）")
    async def executors_prompt_write(slot_id: str, request: Request, body: PromptWriteBody | None = None) -> dict[str, Any]:
        payload = body.model_dump() if body else {}
        actor_id = _require_owner_actor(request, payload.get("actor"), "写入托管提示词")
        return X.write_prompt(db, actor_id, slot_id, settings, text=payload.get("text"), kind=payload.get("kind") or "prompt")

    # ------------------------------ 触发调用（点一下直接叫醒 AI） ------------------------------
    @router.get("/trigger/presets", summary="触发调用：可用预设、目标与上游（TTT 触发台）可用性（只读）")
    async def trigger_presets() -> dict[str, Any]:
        return await asyncio.to_thread(TR.presets, settings)

    @router.get("/trigger/recent", summary="触发调用：最近触发记录（代理 TTT 触发审计，只读）")
    async def trigger_recent() -> dict[str, Any]:
        return await asyncio.to_thread(TR.recent, settings)

    @router.post("/trigger", summary="触发调用：执行一个预设或自定义消息，即让 W1 / 马维斯立即开跑（仅主控 / Owner）")
    async def trigger_run(request: Request, body: TriggerBody) -> dict[str, Any]:
        payload = body.model_dump(exclude_unset=True)
        actor_id = _require_owner_actor(request, payload.get("actor"), "触发调用 AI")
        payload["actor"] = actor_id
        return await asyncio.to_thread(TR.run, settings, actor_id, payload)

    @router.get("/trigger/timers", summary="定时任务开关：列出本机 WorkBuddy 自动化及状态（只读，代理 TTT 触发台）")
    async def trigger_timers() -> dict[str, Any]:
        return await asyncio.to_thread(TR.timers, settings)

    @router.post("/trigger/timers", summary="定时任务开关：pause / resume / pause_all / resume_all 本机 WorkBuddy 自动化（仅主控 / Owner）")
    async def trigger_timers_set(request: Request, body: TimerActionBody) -> dict[str, Any]:
        payload = body.model_dump(exclude_unset=True)
        actor_id = _require_owner_actor(request, payload.get("actor"), "启停定时任务")
        return await asyncio.to_thread(TR.set_timers, settings, actor_id, payload.get("action") or "", payload.get("ids"))

    @router.get("/trigger/marvis-timers", summary="马维斯定时任务开关：列出 TTT 马维斯 schedules/*.yaml 的 6 条定时及状态（只读）")
    async def trigger_marvis_timers() -> dict[str, Any]:
        return await asyncio.to_thread(TR.marvis_timers, settings)

    @router.post("/trigger/marvis-timers", summary="马维斯定时任务开关：pause / resume / pause_all / resume_all（改 yaml status 1/0；仅主控 / Owner）")
    async def trigger_marvis_timers_set(request: Request, body: TimerActionBody) -> dict[str, Any]:
        payload = body.model_dump(exclude_unset=True)
        actor_id = _require_owner_actor(request, payload.get("actor"), "启停马维斯定时任务")
        return await asyncio.to_thread(TR.set_marvis_timers, settings, actor_id, payload.get("action") or "", payload.get("ids"))

    app.include_router(router)

    # ------------------------------ 前端静态托管（SPA） ------------------------------
    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str) -> Any:
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse({"error": "not_found", "message": f"接口不存在：/{full_path}"}, status_code=404)
        base = Path(settings.web_dist).resolve()
        index = base / "index.html"
        if full_path:
            target = (base / full_path).resolve()
            try:
                inside = target == base or base in target.parents
            except Exception:
                inside = False
            if inside and target.is_file():
                return FileResponse(target)
        if index.is_file():
            return FileResponse(index)
        return JSONResponse(
            {
                "service": "v2-task-center",
                "version": __version__,
                "message": "前端尚未构建：请在 web/ 下执行构建，或直接访问 /api/docs 查看接口文档。",
                "docs": "/api/docs",
            }
        )

    return app


def _default_app() -> FastAPI:  # pragma: no cover - 供 uvicorn 字符串导入
    return create_app()
