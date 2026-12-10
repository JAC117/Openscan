"""Thread-safe bus monitor & live operation progress pub/sub hub."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import asdict
import threading
from typing import Any

from ..adapters.base import BusFrameEvent
from .models import OperationProgressOut


class SessionEventHub:
    """Manages WebSocket subscriber queues for CAN/UDS bus frames and operation progress."""

    def __init__(self, *, history_maxlen: int = 250) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None

        self._frames_lock = threading.Lock()
        self._frame_history: deque[dict[str, Any]] = deque(maxlen=history_maxlen)
        self._ws_queues: set[asyncio.Queue[dict[str, Any]]] = set()

        self._progress_lock = threading.Lock()
        self._progress: dict[str, Any] = OperationProgressOut().model_dump()
        self._progress_ws_queues: set[asyncio.Queue[dict[str, Any]]] = set()

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def on_bus_frame(self, event: BusFrameEvent) -> None:
        payload = asdict(event)
        with self._frames_lock:
            self._frame_history.append(payload)
            queues = list(self._ws_queues)
        if not queues:
            return
        loop = self._loop
        for queue in queues:
            if loop and loop.is_running():
                try:
                    loop.call_soon_threadsafe(self._enqueue_nowait, queue, payload)
                except RuntimeError:
                    pass
            else:
                self._enqueue_nowait(queue, payload)

    @staticmethod
    def _enqueue_nowait(queue: asyncio.Queue[dict[str, Any] | None], item: dict[str, Any] | None) -> None:
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    @staticmethod
    def _enqueue_latest(queue: asyncio.Queue[dict[str, Any] | None], item: dict[str, Any] | None) -> None:
        try:
            while queue.full():
                queue.get_nowait()
            queue.put_nowait(item)
        except Exception:
            pass

    def shutdown(self) -> None:
        """Signal all open bus-monitor and progress WebSocket loops to close cleanly."""
        loop = self._loop
        self._loop = None
        with self._frames_lock:
            frame_queues = list(self._ws_queues)
        with self._progress_lock:
            progress_queues = list(self._progress_ws_queues)
        for queue in (*frame_queues, *progress_queues):
            if loop and loop.is_running():
                try:
                    loop.call_soon_threadsafe(self._enqueue_latest, queue, None)
                except RuntimeError:
                    pass
            else:
                self._enqueue_latest(queue, None)

    def update_progress(
        self,
        *,
        operation: str,
        title: str,
        detail: str = "",
        current: int = 0,
        total: int = 0,
        percent: int | None = None,
        module: str | None = None,
        bus: str | None = None,
        blocks_read: int = 0,
        active: bool = True,
    ) -> None:
        computed_pct = percent
        if computed_pct is None and total > 0:
            computed_pct = max(0, min(100, int(round((current / total) * 100))))
        payload = {
            "active": active,
            "operation": operation,
            "title": title,
            "detail": detail,
            "current": current,
            "total": total,
            "percent": computed_pct,
            "module": module,
            "bus": bus,
            "blocks_read": blocks_read,
        }
        with self._progress_lock:
            self._progress = payload
            queues = list(self._progress_ws_queues)
        if not queues:
            return
        loop = self._loop
        for queue in queues:
            if loop and loop.is_running():
                try:
                    loop.call_soon_threadsafe(self._enqueue_latest, queue, payload)
                except RuntimeError:
                    pass
            else:
                self._enqueue_latest(queue, payload)

    def clear_progress(self) -> None:
        self.update_progress(operation="idle", title="", detail="", active=False)

    def get_progress(self) -> OperationProgressOut:
        with self._progress_lock:
            return OperationProgressOut(**self._progress)

    def subscribe_progress(self) -> tuple[dict[str, Any], asyncio.Queue[dict[str, Any] | None]]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=32)
        with self._progress_lock:
            self._progress_ws_queues.add(queue)
            snapshot = dict(self._progress)
        return snapshot, queue

    def unsubscribe_progress(self, queue: asyncio.Queue[dict[str, Any] | None]) -> None:
        with self._progress_lock:
            self._progress_ws_queues.discard(queue)

    def subscribe_bus_monitor(self) -> tuple[list[dict[str, Any]], asyncio.Queue[dict[str, Any] | None]]:
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=200)
        with self._frames_lock:
            self._ws_queues.add(queue)
            history = list(self._frame_history)
        return history, queue

    def unsubscribe_bus_monitor(self, queue: asyncio.Queue[dict[str, Any] | None]) -> None:
        with self._frames_lock:
            self._ws_queues.discard(queue)

    def clear_bus_history(self) -> None:
        with self._frames_lock:
            self._frame_history.clear()
