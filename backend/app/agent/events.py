"""运行事件总线：每个 run 维护订阅者队列，SSE 从队列消费。"""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import dataclass, field
from typing import Any


@dataclass
class _RunChannel:
    """单个 run 的广播通道。"""

    subscribers: list[queue.Queue] = field(default_factory=list)


_lock = threading.Lock()
_channels: dict[int, _RunChannel] = {}
CLOSE_EVENT = "__close__"


def subscribe(run_id: int) -> queue.Queue:
    """订阅某个 run 的事件。"""
    channel = _channels.setdefault(run_id, _RunChannel())
    subscriber: queue.Queue = queue.Queue()
    with _lock:
        channel.subscribers.append(subscriber)
    return subscriber


def unsubscribe(run_id: int, subscriber: queue.Queue) -> None:
    """取消订阅并清理空通道。"""
    with _lock:
        channel = _channels.get(run_id)
        if channel is None:
            return
        if subscriber in channel.subscribers:
            channel.subscribers.remove(subscriber)
        if not channel.subscribers:
            _channels.pop(run_id, None)


def publish(run_id: int, event: str, data: dict[str, Any]) -> None:
    """广播事件（无订阅者时丢弃）。"""
    with _lock:
        channel = _channels.get(run_id)
        subscribers = list(channel.subscribers) if channel else []
    for subscriber in subscribers:
        subscriber.put({"event": event, "data": data})


def close(run_id: int) -> None:
    """通知所有订阅者流结束。"""
    with _lock:
        channel = _channels.get(run_id)
        subscribers = list(channel.subscribers) if channel else []
    for subscriber in subscribers:
        subscriber.put({"event": CLOSE_EVENT, "data": {}})


def sse_format(event: str, data: dict[str, Any]) -> str:
    """序列化为 SSE 报文。"""
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"
