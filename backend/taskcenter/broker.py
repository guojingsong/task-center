"""进程内 SSE 广播：写操作提交后 publish，所有 /api/v1/stream 订阅者即时收到。

约束：单进程单 event loop（uvicorn 1 worker）。接入 V2 后如做多 worker，
需把 publish 改为跨进程通道（见 docs/02-验收清单与接入方案.md）。
"""
from __future__ import annotations

import asyncio
from typing import Any


class EventBroker:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self.last_seq: int = 0

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(self, event: dict[str, Any]) -> None:
        seq = event.get("seq")
        if isinstance(seq, int) and seq > self.last_seq:
            self.last_seq = seq
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # 慢消费者：丢弃最旧一条，保证最新事件能送达
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except Exception:
                    pass

    def notify(self, kind: str, data: dict[str, Any]) -> None:
        """发送非持久化控制消息（如 hello / resync）。"""
        msg = {"type": kind, "data": data}
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except Exception:
                pass
