"""Exceptions raised by Echo configuration and synchronization operations."""

from __future__ import annotations

from dataclasses import dataclass
from types import TracebackType
from typing import Self, final


@final
class ErrorCapture:
    """Keep Python exceptions on the Python side of a native callback boundary."""

    def __init__(self) -> None:
        self.error: BaseException | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        self.error = exc

        return exc is not None


class EchoError(Exception):
    """Base class for Echo runtime errors."""


class RuntimeStateError(EchoError):
    """An operation is incompatible with the runtime's lifecycle."""


class SystemInUseError(EchoError):
    """A system still has an open logging context."""


@dataclass(frozen=True)
class CallbackFailure:
    sink: object | None
    operation: str
    exception: Exception


@final
class SinkError(EchoError):
    """Callback failures collected by a flush or close barrier."""

    def __init__(self, failures: tuple[CallbackFailure, ...]) -> None:
        self.failures = failures
        first = failures[0]

        super().__init__(
            f"{len(failures)} Echo callback failure(s); {first.operation}: {first.exception}"
        )
        self.__cause__ = first.exception
