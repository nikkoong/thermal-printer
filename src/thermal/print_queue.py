"""A print queue that waits for the printer.

The printer sleeps after a few minutes and only wakes when someone presses its button.  Instead
of failing, queued prints wait for it, then come out in order.  Only problems that happen before
any paper moves are retried, so nothing is ever printed twice.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .printer import PrinterManager
from .render import PrintRequest
from .transports import PrinterNotReady, TransportError

RETRY_SECONDS = 2.0
GIVE_UP_SECONDS = 15 * 60
KEEP_FINISHED_SECONDS = 120
MAX_WAITING = 50


@dataclass
class QueuedPrint:
    title: str
    make_request: Callable[[], PrintRequest]
    copies: int = 1
    payload: dict[str, Any] | None = None
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    state: str = "waiting"  # waiting | printing | done | failed | cancelled
    message: str = ""
    job: dict[str, Any] | None = None
    created: float = field(default_factory=time.monotonic)
    finished: float | None = None

    @property
    def active(self) -> bool:
        return self.finished is None

    def finish(self, state: str, message: str = "") -> None:
        self.state = state
        self.message = message
        self.finished = time.monotonic()

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "state": self.state,
            "message": self.message,
            "job": self.job,
        }


class PrintQueue:
    def __init__(self, manager: PrinterManager) -> None:
        self.manager = manager
        self._items: list[QueuedPrint] = []
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def add(self, item: QueuedPrint) -> QueuedPrint:
        if sum(entry.active for entry in self._items) >= MAX_WAITING:
            raise ValueError("Too many prints are waiting. Cancel some first.")
        self._items.append(item)
        self._wake.set()
        return item

    def list(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        self._items = [
            item
            for item in self._items
            if item.finished is None or now - item.finished < KEEP_FINISHED_SECONDS
        ]
        return [item.as_dict() for item in self._items]

    def cancel(self, item_id: str) -> bool:
        """Cancel a waiting print.  One that has started cannot be stopped."""
        for item in self._items:
            if item.id == item_id and item.state == "waiting":
                item.finish("cancelled")
                self._wake.set()
                return True
        return False

    async def _run(self) -> None:
        while True:
            item = next((entry for entry in self._items if entry.active), None)
            self._wake.clear()
            if item is None:
                await self._wake.wait()
                continue
            try:
                await self._attempt(item)
            except Exception as exc:  # One bad print must not stop the rest.
                item.finish("failed", str(exc))

    async def _attempt(self, item: QueuedPrint) -> None:
        try:
            if not self.manager.ready:
                await self.manager.connect()
            if not item.active:  # Cancelled while connecting.
                return
            item.state = "printing"
            item.message = ""
            result = await self.manager.print_request(
                item.make_request(), copies=item.copies, payload=item.payload
            )
        except PrinterNotReady as exc:
            if not item.active:
                return
            if time.monotonic() - item.created > GIVE_UP_SECONDS:
                item.finish("failed", str(exc))
                return
            item.state = "waiting"
            item.message = str(exc)
            # Cancelling wakes this early.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), RETRY_SECONDS)
        except (TransportError, ValueError) as exc:
            item.finish("failed", str(exc))
        else:
            item.job = result["job"]
            item.finish("done")
