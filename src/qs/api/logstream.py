"""Log records onto the event bus, for ``/api/info/ws`` (``req:qs-log-records-on-info-stream``).

The bluesky-queueserver form (c0366e5, c6e1754): every record reaching the root logger becomes
``{name, level, levelno, message, time, module, lineno}`` under ``log_message``, so a client can
filter by logger or by level. Logger levels are not changed.

Two things upstream does not need, because its records come from a worker process with no
websocket in it: the HTTP/websocket transport's own loggers are skipped (at DEBUG, each streamed
record would make websockets log the frame that carried it, without end), and a record logged
while one is being streamed on the same thread is dropped rather than recursed into.
"""

from __future__ import annotations

import logging
import threading

from qs.diagnostics import CredentialMask
from qs.engine import EventBus, EventKind

_TRANSPORT = ("uvicorn", "websockets", "starlette", "fastapi", "httpx", "httpcore", "asyncio")


class LogStream(logging.Handler):
    def __init__(self, events: EventBus) -> None:
        super().__init__()
        self._events = events
        self._busy = threading.local()
        self.addFilter(CredentialMask())

    def install(self) -> None:
        logging.getLogger().addHandler(self)

    def uninstall(self) -> None:
        logging.getLogger().removeHandler(self)

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name.split(".")[0] in _TRANSPORT:
            return False
        return bool(super().filter(record))

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(self._busy, "active", False):
            return
        self._busy.active = True
        try:
            self._events.emit(
                EventKind.LOG_MESSAGE,
                name=record.name,
                level=record.levelname,
                levelno=record.levelno,
                message=self.format(record),
                time=record.created,
                module=record.module,
                lineno=record.lineno,
            )
        except Exception:  # noqa: BLE001 - a log handler must never raise into the caller
            self.handleError(record)
        finally:
            self._busy.active = False
