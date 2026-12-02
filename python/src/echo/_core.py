"""Python ownership and callbacks around one native Echo worker and queue."""

from __future__ import annotations

import ctypes
import inspect
import sys
import threading
import traceback
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Self, cast, final

from ._abi import FilterCallback, FlushCallback, Native, SubmitCallback, text
from .errors import (
    CallbackFailure,
    ErrorCapture,
    RuntimeStateError,
    SinkError,
    SystemInUseError,
)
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
    validate_fields,
)
from .sinks import CallbackSink, Sink

POINTER = ctypes.c_void_p
POLICIES = tuple(LevelPolicy)
OUTCOMES = tuple(LogOutcome)


@final
class System:
    def __init__(
        self, runtime: Runtime, name: str, parent: System | None, level: Level
    ) -> None:
        self.owner = runtime
        self._parent = parent
        self.contexts: set[Context] = set()
        self.handle = POINTER()
        self._label = f"{parent.label}.{name}" if parent else name

        runtime.native.check(
            "echo_runtime_system_register",
            [POINTER, ctypes.c_char_p, POINTER, ctypes.POINTER(POINTER)],
            runtime.handle,
            text(name),
            parent.handle if parent else None,
            ctypes.byref(self.handle),
        )

        runtime.native.check(
            "echo_system_level_set",
            [POINTER, ctypes.c_int, ctypes.c_int],
            self.handle,
            int(level),
            POLICIES.index(LevelPolicy.LOCAL_ONLY),
        )

    @property
    def label(self) -> str:
        return self._label

    @property
    def parent(self) -> System | None:
        return self._parent

    @property
    def level(self) -> Level:
        with self.owner.condition:
            self.owner.require_configurable()
            self.owner.require_system(self)

            return Level(
                self.owner.native.integer(
                    "echo_system_level_get", [POINTER], self.handle
                )
            )

    @level.setter
    def level(self, value: Level) -> None:
        self.set_level(value)

    def set_level(
        self, level: Level, policy: LevelPolicy = LevelPolicy.OVERRIDE
    ) -> None:
        with self.owner.condition:
            self.owner.require_configurable()
            self.owner.require_system(self)
            self.owner.native.check(
                "echo_system_level_set",
                [POINTER, ctypes.c_int, ctypes.c_int],
                self.handle,
                int(Level(level)),
                POLICIES.index(LevelPolicy(policy)),
            )

    def child(self, name: str, *, level: Level = Level.TRACE) -> System:
        return self.owner.system(name, parent=self, level=level)

    def context(self, **fields: FieldValue) -> Context:
        return Context(self, fields=fields)

    def unregister(self) -> None:
        runtime = self.owner

        with runtime.condition:
            runtime.require_configurable()
            runtime.require_system(self)

            if any(not context.closed for context in self.contexts):
                raise SystemInUseError("System still has live contexts")

            runtime.native.check(
                "echo_runtime_system_unregister",
                [POINTER, POINTER],
                runtime.handle,
                self.handle,
            )
            runtime.systems.remove(self)
            self.handle = POINTER()

            for child in runtime.systems:
                if child._parent is self:
                    child._parent = self._parent


@final
class Runtime:
    def __init__(
        self,
        *,
        sinks: Iterable[Sink | Callable[[Record], None]] = (),
        queue_capacity: int = 256,
        saturation_policy: QueuePolicy = QueuePolicy.BLOCK,
        filter: Filter | None = None,
        library_path: str | Path | None = None,
    ) -> None:
        if type(queue_capacity) is not int or not 0 < queue_capacity < (1 << 64):
            raise ValueError("queue_capacity must be a positive uint64")

        self.native = Native(library_path)
        self.condition = threading.Condition(threading.RLock())
        self.handle = POINTER()
        self._state = "new"
        self.active = 0
        self.local = threading.local()
        self.systems: set[System] = set()
        self._sinks: list[Sink] = []
        self._callbacks: list[object] = []
        self._pending: dict[tuple[Sink | None, str], CallbackFailure] = {}
        self._callback_lock = threading.Lock()
        self._close_error: BaseException | None = None
        self._statistics = Statistics()
        self._filter = filter
        self._limits = Limits(
            *(
                self.native.integer("echo_binding_limit_get", [ctypes.c_uint32], index)
                for index in range(8)
            )
        )

        self.native.check(
            "echo_binding_runtime_create",
            [ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(POINTER)],
            queue_capacity,
            int(QueuePolicy(saturation_policy) is QueuePolicy.DROP_NEWEST),
            ctypes.byref(self.handle),
        )

        try:
            callback = FilterCallback(self._filter_record)
            self._callbacks.append(callback)
            self.native.check(
                "echo_runtime_filter_set",
                [POINTER, FilterCallback, POINTER],
                self.handle,
                callback,
                None,
            )

            for sink in sinks:
                self.add_sink(sink)
        except BaseException:
            self.close()
            raise

    @property
    def library_path(self) -> Path:
        return self.native.path

    @property
    def running(self) -> bool:
        return self._state == "running"

    @property
    def limits(self) -> Limits:
        return self._limits

    @property
    def filter(self) -> Filter | None:
        return self._filter

    @filter.setter
    def filter(self, value: Filter | None) -> None:
        with self.condition:
            self.require_configurable()
            self._filter = value

    @property
    def statistics(self) -> Statistics:
        with self.condition:
            if self._state in {"closing", "closed"}:
                return self._statistics

            return self._read_statistics()

    def _read_statistics(self) -> Statistics:
        values = (ctypes.c_uint64 * 9)()
        self.native.check(
            "echo_runtime_statistics_get", [POINTER, POINTER], self.handle, values
        )
        return Statistics(*(cast(int, values[index]) for index in range(9)))

    def require_configurable(self) -> None:
        nested = getattr(self.local, "depth", 0) > 0

        if self._state not in {"new", "running"} and not (
            self._state == "closing" and nested
        ):
            raise RuntimeStateError("The runtime is closing or closed")

    def require_system(self, system: System) -> None:
        if system not in self.systems:
            raise RuntimeStateError("System is not registered with this runtime")

    def require_outside_worker(self) -> None:
        if self.handle.value and self.native.integer(
            "echo_binding_is_worker", [POINTER], self.handle
        ):
            raise RuntimeStateError("A sink callback cannot wait for its own worker")

    @contextmanager
    def operation(self, context: Context | None = None) -> Generator[None]:
        with self.condition:
            self.require_configurable()

            if context is not None:
                context.require_open()
                context.active += 1

            self.active += 1
            self.local.depth = getattr(self.local, "depth", 0) + 1

        try:
            yield
        finally:
            with self.condition:
                self.active -= 1
                self.local.depth -= 1

                if context is not None:
                    context.active -= 1

                self.condition.notify_all()

    @contextmanager
    def borrow_native(self) -> Generator[POINTER]:
        """Pin EchoRuntime* during a synchronous call into a native consumer."""
        with self.operation():
            yield self.handle

    def system(
        self, name: str, *, parent: System | None = None, level: Level = Level.TRACE
    ) -> System:
        if not name or "." in name:
            raise ValueError("System names must be nonempty and contain no dots")

        with self.condition:
            self.require_configurable()

            if parent is not None:
                self.require_system(parent)

            label = f"{parent.label}.{name}" if parent else name

            if len(text(label)) >= self.limits.system_label_length:
                raise ValueError("System label exceeds native byte capacity")

            system = System(self, name, parent, Level(level))
            self.systems.add(system)

            return system

    def _failure(self, sink: Sink | None, operation: str, error: BaseException) -> None:
        exception = error if isinstance(error, Exception) else RuntimeError(str(error))

        with self._callback_lock:
            _ = self._pending.setdefault(
                (sink, operation), CallbackFailure(sink, operation, exception)
            )

    def _filter_record(self, handle: int, _user_data: int) -> int:
        accepted = False

        with ErrorCapture() as capture:
            callback = self._filter
            accepted = callback is None or callback(self.native.record(handle))

        if capture.error is not None:
            self._failure(None, "filter", capture.error)

            return 0

        return int(accepted)

    def add_sink(self, sink: Sink | Callable[[Record], None]) -> None:
        if not isinstance(sink, Sink):
            sink = CallbackSink(sink)

        selected = sink

        def submit(handle: int) -> int:
            with ErrorCapture() as capture:
                selected.submit(self.native.record(handle))

            if capture.error is not None:
                self._failure(selected, "submit", capture.error)

                return 1

            return 0

        def flush() -> int:
            with ErrorCapture() as capture:
                selected.flush()

            if capture.error is not None:
                self._failure(selected, "flush", capture.error)

                return 1

            return 0

        def filter_record(handle: int, _user_data: int) -> int:
            accepted = False

            with ErrorCapture() as capture:
                callback = selected.filter
                accepted = selected.enabled and (
                    callback is None or callback(self.native.record(handle))
                )

            if capture.error is not None:
                self._failure(selected, "filter", capture.error)

                return 0

            return int(accepted)

        with self.condition:
            if self._state != "new":
                raise RuntimeStateError("Register sinks before starting the runtime")

            selected.claim(self)
            callbacks = (
                SubmitCallback(submit),
                FlushCallback(flush),
                FilterCallback(filter_record),
            )
            handle = POINTER()
            self.native.check(
                "echo_binding_sink_create",
                [
                    SubmitCallback,
                    FlushCallback,
                    FilterCallback,
                    ctypes.POINTER(POINTER),
                ],
                *callbacks,
                ctypes.byref(handle),
            )

            try:
                self.native.check(
                    "echo_runtime_sink_register",
                    [POINTER, POINTER],
                    self.handle,
                    handle,
                )
            except BaseException:
                _ = self.native.call("echo_sink_destroy", None, [POINTER], handle)
                selected.finish()
                raise

            self._callbacks.extend(callbacks)
            self._sinks.append(selected)

    def start(self) -> None:
        with self.condition:
            if self._state != "new":
                raise RuntimeStateError("The runtime can only be started once")

            self.native.check("echo_runtime_start", [POINTER], self.handle)
            self._state = "running"

    def _raise_failures(self) -> None:
        with self._callback_lock:
            failures = tuple(self._pending.values())
            self._pending.clear()

        if failures:
            raise SinkError(failures)

    def flush(self) -> None:
        self.require_outside_worker()

        with self.operation():
            if not self.running:
                raise RuntimeStateError("The runtime has not started")

            try:
                self.native.check("echo_runtime_flush", [POINTER], self.handle)
            finally:
                self._raise_failures()

    def close(self) -> None:
        with self.condition:
            self.require_outside_worker()

            if getattr(self.local, "depth", 0):
                raise RuntimeStateError(
                    "Cannot close a runtime from an active logging or borrowed-handle operation"
                )

            while self._state == "closing":
                _ = self.condition.wait()

            if self._state == "closed":
                if self._close_error is not None:
                    raise self._close_error

                return

            self._state = "closing"

            while self.active:
                _ = self.condition.wait()

        with ErrorCapture() as capture:
            self.native.check("echo_runtime_close", [POINTER], self.handle)

        self._close_error = capture.error

        try:
            self._statistics = self._read_statistics()

            for system in self.systems:
                for context in list(system.contexts):
                    context.close()

            _ = self.native.call("echo_runtime_destroy", None, [POINTER], self.handle)
            self.handle = POINTER()

            for sink in self._sinks:
                with ErrorCapture() as capture:
                    sink.finish()

                if capture.error is not None:
                    self._failure(sink, "close", capture.error)

            self._callbacks.clear()

            try:
                self._raise_failures()
            except SinkError as error:
                self._close_error = error

        finally:
            with self.condition:
                self._state = "closed"
                self.condition.notify_all()

        if self._close_error is not None:
            raise self._close_error

    def __enter__(self) -> Self:
        self.start()

        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            self.close()
        except BaseException:
            if exc is None:
                raise

    def emit_record(
        self,
        context: Context,
        level: Level,
        message: object,
        args: tuple[object, ...],
        fields: Mapping[str, FieldValue] | None,
        origin: tuple[str, int, str],
        exc_info: bool
        | tuple[type[BaseException], BaseException, TracebackType | None],
    ) -> LogOutcome:
        if not self.running or context.closed:
            return LogOutcome.SILENCED_CLOSED

        with self.operation(context):
            if self.native.integer("echo_binding_is_worker", [POINTER], self.handle):
                return self._silenced_attempt(context, level)

            if level < context.system.level:
                return self._silenced_attempt(context, level)

            if getattr(self.local, "formatting", False):
                return LogOutcome.SILENCED_RECURSIVE

            self.local.formatting = True

            try:
                return self._submit(
                    context, level, message, args, fields, origin, exc_info
                )
            finally:
                self.local.formatting = False

    def _silenced_attempt(self, context: Context, level: Level) -> LogOutcome:
        outcome = self.native.integer(
            "echo_binding_message_log",
            [
                POINTER,
                ctypes.c_uint32,
                ctypes.c_char_p,
                ctypes.c_uint32,
                ctypes.c_char_p,
            ],
            context.handle,
            int(level),
            b"",
            0,
            b"",
        )

        return OUTCOMES[outcome]

    def _submit(
        self,
        context: Context,
        level: Level,
        message: object,
        args: tuple[object, ...],
        fields: Mapping[str, FieldValue] | None,
        origin: tuple[str, int, str],
        exc_info: bool
        | tuple[type[BaseException], BaseException, TracebackType | None],
    ) -> LogOutcome:

        formatted = str(message) % args if args else str(message)

        if exc_info:
            exception = sys.exc_info() if exc_info is True else exc_info
            formatted += "\n" + "".join(traceback.format_exception(*exception))

        selected = context

        if fields:
            selected = context.bind(fields)

        try:
            outcome = self.native.integer(
                "echo_binding_message_log",
                [
                    POINTER,
                    ctypes.c_uint32,
                    ctypes.c_char_p,
                    ctypes.c_uint32,
                    ctypes.c_char_p,
                ],
                selected.handle,
                int(level),
                text(origin[0]),
                origin[1],
                text(formatted),
            )

            return OUTCOMES[outcome]
        finally:
            if selected is not context:
                selected.close()


@final
class Context:
    """A system plus scalar fields and spans. bind()/span() leave the source alone."""

    def __init__(
        self,
        system: System,
        *,
        fields: Mapping[str, FieldValue] | None = None,
        spans: tuple[str, ...] = (),
    ) -> None:
        runtime = system.owner
        limits = runtime.limits
        values = validate_fields(fields if fields is not None else {}, limits)
        if len(values) > limits.field_count or len(spans) > limits.span_count:
            raise ValueError("Bound fields or spans exceed native capacity")

        for value in values.values():
            if (
                isinstance(value, str)
                and len(text(value)) >= limits.field_string_length
            ):
                raise ValueError("Bound field string exceeds native byte capacity")

        for span in spans:
            if len(text(span)) >= limits.span_length:
                raise ValueError("Span exceeds native byte capacity")

        with runtime.condition:
            runtime.require_configurable()
            runtime.require_system(system)
            self._system = system
            self._fields = MappingProxyType(values)
            self._spans = tuple(spans)
            self._closed = False
            self.active = 0
            self.handle = ctypes.c_void_p()

            runtime.native.check(
                "echo_context_create",
                [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                runtime.handle,
                system.handle,
                ctypes.byref(self.handle),
            )

            try:
                for key, value in values.items():
                    runtime.native.field(self.handle, key, value)

                for span in spans:
                    runtime.native.check(
                        "echo_context_span_push",
                        [ctypes.c_void_p, ctypes.c_char_p],
                        self.handle,
                        text(span),
                    )
            except BaseException:
                _ = runtime.native.call(
                    "echo_context_destroy", None, [ctypes.c_void_p], self.handle
                )
                self.handle = ctypes.c_void_p()
                raise

            system.contexts.add(self)

    @property
    def system(self) -> System:
        return self._system

    @property
    def fields(self) -> Mapping[str, FieldValue]:
        return self._fields

    @property
    def spans(self) -> tuple[str, ...]:
        return self._spans

    @property
    def closed(self) -> bool:
        with self.system.owner.condition:
            return self._closed

    def require_open(self) -> None:
        if self._closed:
            raise RuntimeStateError("The logging context is closed")

    def bind(
        self, fields: Mapping[str, FieldValue] | None = None, **values: FieldValue
    ) -> Context:
        with self.system.owner.condition:
            self.require_open()
            merged = dict(self.fields)
            merged.update(fields if fields is not None else {})
            merged.update(values)

            return Context(self.system, fields=merged, spans=self.spans)

    def clone(self) -> Context:
        return self.bind()

    def without_fields(self, *keys: str) -> Context:
        with self.system.owner.condition:
            self.require_open()
            fields = {
                key: value for key, value in self.fields.items() if key not in keys
            }

            return Context(self.system, fields=fields, spans=self.spans)

    def span(self, name: str, **fields: FieldValue) -> Context:
        """Return a child context, usable as `with context.span('request') as log:`."""
        with self.system.owner.condition:
            self.require_open()
            merged = dict(self.fields)
            merged.update(fields)

            return Context(self.system, fields=merged, spans=(*self.spans, name))

    def close(self) -> None:
        runtime = self.system.owner

        with runtime.condition:
            if self._closed:
                return

            runtime.require_outside_worker()

            if self.active and getattr(runtime.local, "depth", 0):
                raise RuntimeStateError(
                    "Cannot close a context from an active operation"
                )
            self._closed = True

            while self.active:
                _ = runtime.condition.wait()

            if self.handle.value:
                _ = runtime.native.call(
                    "echo_context_destroy", None, [ctypes.c_void_p], self.handle
                )
                self.handle = ctypes.c_void_p()

            self.system.contexts.discard(self)

    @contextmanager
    def borrow_native(self) -> Generator[ctypes.c_void_p]:
        """Borrow EchoContext* for a synchronous native call; never free or retain it."""
        with self.system.owner.operation(self):
            yield self.handle

    def __enter__(self) -> Self:
        self.require_open()

        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def is_enabled_for(self, level: Level) -> bool:
        level = Level(level)
        runtime = self.system.owner

        with runtime.condition:
            return runtime.running and not self._closed and level >= self.system.level

    def log(
        self,
        level: Level,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        exc_info: bool
        | tuple[type[BaseException], BaseException, TracebackType | None] = False,
        stacklevel: int = 1,
        origin: tuple[str, int, str] | None = None,
    ) -> LogOutcome:
        """Capture a record; interpolate %-style arguments only after level checks."""
        if type(stacklevel) is not int or stacklevel < 1:
            raise ValueError("stacklevel must be a positive integer")

        if origin is None:
            try:
                frame = inspect.currentframe()
            except ValueError:
                origin = ("?", 0, "")
            else:
                for _ in range(stacklevel):
                    if frame is not None:
                        frame = frame.f_back

                origin = (
                    (frame.f_code.co_filename, frame.f_lineno, frame.f_code.co_name)
                    if frame
                    else ("?", 0, "")
                )
                del frame

        return self.system.owner.emit_record(
            self, Level(level), message, args, fields, origin, exc_info
        )

    def trace(
        self,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        stacklevel: int = 1,
    ) -> LogOutcome:
        return self.log(
            Level.TRACE, message, *args, fields=fields, stacklevel=stacklevel + 1
        )

    def debug(
        self,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        stacklevel: int = 1,
    ) -> LogOutcome:
        return self.log(
            Level.DEBUG, message, *args, fields=fields, stacklevel=stacklevel + 1
        )

    def info(
        self,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        stacklevel: int = 1,
    ) -> LogOutcome:
        return self.log(
            Level.INFO, message, *args, fields=fields, stacklevel=stacklevel + 1
        )

    def notice(
        self,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        stacklevel: int = 1,
    ) -> LogOutcome:
        return self.log(
            Level.NOTICE, message, *args, fields=fields, stacklevel=stacklevel + 1
        )

    def warning(
        self,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        stacklevel: int = 1,
    ) -> LogOutcome:
        return self.log(
            Level.WARNING, message, *args, fields=fields, stacklevel=stacklevel + 1
        )

    def error(
        self,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        stacklevel: int = 1,
    ) -> LogOutcome:
        return self.log(
            Level.ERROR, message, *args, fields=fields, stacklevel=stacklevel + 1
        )

    def critical(
        self,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        stacklevel: int = 1,
    ) -> LogOutcome:
        return self.log(
            Level.CRITICAL, message, *args, fields=fields, stacklevel=stacklevel + 1
        )

    def exception(
        self,
        message: object,
        *args: object,
        fields: Mapping[str, FieldValue] | None = None,
        stacklevel: int = 1,
    ) -> LogOutcome:
        return self.log(
            Level.ERROR,
            message,
            *args,
            fields=fields,
            exc_info=True,
            stacklevel=stacklevel + 1,
        )
