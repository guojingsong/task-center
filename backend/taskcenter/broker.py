"""进程内 SSE 广播：每订阅者有界队列、溢出显式断开、事件单次编码扇出。

依据 V2 模式卡 P-68（事件订阅与 SSE）：
- **有界队列**：每个订阅者一个容量为 ``capacity`` 的 asyncio.Queue；发布非阻塞。
- **溢出显式断开**：队列满时不静默丢事件、不阻塞其他订阅者——把该订阅者移出广播集合，
  清空积压并只投递一条 ``event: overflow``（带当前 seq 与容量），随后服务端主动断开该流；
  客户端收到后按 ``Last-Event-ID`` 补发或全量刷新。
- **单次编码扇出**：一条事件只序列化/拼帧一次（``EventBroker.encode_event``），同一帧字符串发给所有订阅者。

约束：单进程单 event loop（uvicorn 1 worker）。接入 V2 后如做多 worker，
需把 publish 改为跨进程通道（见 docs/02-验收清单与接入方案.md）。
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

DEFAULT_CAPACITY = 1000


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


class Subscriber:
    """一个 SSE 订阅：有界队列 + 容量 + 是否已溢出。"""

    __slots__ = ("id", "queue", "capacity", "overflowed")

    def __init__(self, sid: int, capacity: int):
        self.id = sid
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=capacity)
        self.capacity = capacity
        self.overflowed = False


class EventBroker:
    def __init__(self, capacity: int = DEFAULT_CAPACITY) -> None:
        self.capacity = max(1, int(capacity))
        self._subscribers: set[Subscriber] = set()
        self._next_id = 0
        self.last_seq: int = 0
        self.overflow_total: int = 0

    # ------------------------------ 订阅管理 ------------------------------
    def subscribe(self) -> Subscriber:
        self._next_id += 1
        sub = Subscriber(self._next_id, self.capacity)
        self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        self._subscribers.discard(sub)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    # ------------------------------ 帧编码 ------------------------------
    @staticmethod
    def encode_event(event: dict[str, Any]) -> str:
        """一条事件帧只编码一次：``id:`` + ``event: task_event`` + ``data:``。"""
        seq = event.get("seq")
        return f"id: {seq}\nevent: task_event\ndata: {_dumps(event)}\n\n"

    @staticmethod
    def encode_control(kind: str, data: dict[str, Any]) -> str:
        return f"event: {kind}\ndata: {_dumps(data)}\n\n"

    # ------------------------------ 发布 ------------------------------
    def publish(self, event: dict[str, Any]) -> None:
        seq = event.get("seq")
        if isinstance(seq, int) and seq > self.last_seq:
            self.last_seq = seq
        frame = self.encode_event(event)  # 单次编码，随后扇出同一帧字符串
        item = {"kind": "event", "seq": seq if isinstance(seq, int) else None, "frame": frame}
        for sub in list(self._subscribers):
            try:
                sub.queue.put_nowait(item)
            except asyncio.QueueFull:
                # 慢消费者：显式溢出并断开（不静默丢事件，不阻塞其他订阅者）
                self._overflow(sub)

    def notify(self, kind: str, data: dict[str, Any]) -> None:
        """发送非持久化控制消息（如 hello / resync）。"""
        item = {"kind": "ctrl", "seq": None, "frame": self.encode_control(kind, data)}
        for sub in list(self._subscribers):
            try:
                sub.queue.put_nowait(item)
            except asyncio.QueueFull:
                self._overflow(sub)

    def _overflow(self, sub: Subscriber) -> None:
        self._subscribers.discard(sub)
        self.overflow_total += 1
        sub.overflowed = True
        # 清空积压：溢出订阅者只收到一条 overflow 帧，由客户端补发/全量刷新恢复
        while True:
            try:
                sub.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        payload = {"seq": self.last_seq, "capacity": sub.capacity, "reason": "subscriber_overflow"}
        sub.queue.put_nowait({"kind": "overflow", "seq": None, "frame": self.encode_control("overflow", payload)})
