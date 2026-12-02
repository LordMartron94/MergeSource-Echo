"""An opt-in bridge from Python's standard logging module to an Echo context."""

from __future__ import annotations

import logging
from typing import final, override

from ._core import Context
from .errors import ErrorCapture
from .models import Level


@final
class EchoHandler(logging.Handler):
    """Attach explicitly to a logger; Echo never changes global logging settings."""

    def __init__(self, context: Context, level: int = logging.NOTSET) -> None:
        super().__init__(level)

        self.context = context

    @override
    def createLock(self) -> None:
        # Echo serializes sink access. A handler lock held by a blocked producer
        # would deadlock a sink that logs back through this handler.
        self.lock = None

    @override
    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno >= logging.CRITICAL:
            level = Level.CRITICAL
        elif record.levelno >= logging.ERROR:
            level = Level.ERROR
        elif record.levelno >= logging.WARNING:
            level = Level.WARNING
        elif record.levelno >= 25:
            level = Level.NOTICE
        elif record.levelno >= logging.INFO:
            level = Level.INFO
        elif record.levelno >= logging.DEBUG:
            level = Level.DEBUG
        else:
            level = Level.TRACE

        if not self.context.is_enabled_for(level):
            return

        with ErrorCapture() as capture:
            fields = dict(getattr(record, "echo_fields", {}))
            fields.setdefault("logger", record.name)
            _ = self.context.log(
                level,
                self.format(record),
                fields=fields,
                origin=(record.pathname, record.lineno, record.funcName),
            )

        if capture.error is not None and logging.raiseExceptions:
            fallback = logging.getLogger("echo.binding.errors")
            fallback.propagate = False
            fallback.error("Echo handler failed", exc_info=capture.error)

    @override
    def flush(self) -> None:
        # logging.shutdown() may call this after the runtime's context manager exits.
        if self.context.system.owner.running:
            self.context.system.owner.flush()
