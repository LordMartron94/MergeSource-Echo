"""Echo: bounded asynchronous structured logging with explicit runtime ownership."""

from ._core import Context, Runtime, System
from .errors import (
    CallbackFailure,
    EchoError,
    RuntimeStateError,
    SinkError,
    SystemInUseError,
)
from .logging import EchoHandler
from .models import (
    FieldValue,
    Filter,
    Level,
    LevelPolicy,
    Limits,
    LogOutcome,
    QueuePolicy,
    Record,
    Statistics,
)
from .sinks import (
    CallbackSink,
    Color,
    FileSink,
    RotatingFileSink,
    Sink,
    TerminalSink,
    TerminalStyle,
    format_record,
)

__all__ = [
    "CallbackFailure",
    "CallbackSink",
    "Color",
    "Context",
    "EchoError",
    "EchoHandler",
    "FieldValue",
    "FileSink",
    "Filter",
    "Level",
    "LevelPolicy",
    "Limits",
    "LogOutcome",
    "QueuePolicy",
    "Record",
    "RotatingFileSink",
    "Runtime",
    "RuntimeStateError",
    "Sink",
    "SinkError",
    "Statistics",
    "System",
    "SystemInUseError",
    "TerminalSink",
    "TerminalStyle",
    "format_record",
]
