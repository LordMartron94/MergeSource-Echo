"""Fixed-width ctypes declarations; opaque handles never expose C layouts."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Protocol, cast, final

from .errors import EchoError
from .models import FieldValue, Level, Record

SubmitCallback = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
FlushCallback = ctypes.CFUNCTYPE(ctypes.c_uint32)
FilterCallback = ctypes.CFUNCTYPE(ctypes.c_ubyte, ctypes.c_void_p, ctypes.c_void_p)


class Function(Protocol):
    argtypes: list[object]
    restype: object

    def __call__(self, *args: object) -> object: ...


def text(value: object) -> bytes:
    result = str(value).encode("utf-8")

    if b"\0" in result:
        raise ValueError("Echo strings cannot contain NUL bytes")

    return result


@final
class Native:
    def __init__(self, library_path: str | Path | None) -> None:
        configured = library_path or os.environ.get("ECHO_LIBRARY")

        if configured is None:
            name = (
                "echo.dll"
                if sys.platform == "win32"
                else ("libecho.dylib" if sys.platform == "darwin" else "libecho.so")
            )

            for parent in Path(__file__).resolve().parents:
                if (parent / "libs/echo").is_dir() and (
                    parent / "CMakeLists.txt"
                ).is_file():
                    configured = parent / "build/Debug/lib" / name
                    break

        if configured is None:
            raise OSError("Set ECHO_LIBRARY to the shared Echo library")

        self.path = Path(configured).expanduser().resolve()

        try:
            self.library = ctypes.CDLL(str(self.path))
        except OSError as error:
            raise OSError(
                f"Cannot load Echo at {self.path}; build the echo CMake target or set ECHO_LIBRARY"
            ) from error

        try:
            version = self.integer("echo_binding_abi_version")
        except AttributeError as error:
            raise OSError(
                "Rebuild Echo: the loaded library has no Python binding ABI"
            ) from error

        if version != 1:
            raise OSError("Unsupported Echo binding ABI")

    def call(
        self, name: str, result: object, types: list[object], *args: object
    ) -> object:
        function = cast(Function, getattr(self.library, name))
        function.argtypes = types
        function.restype = result

        return function(*args)

    def integer(
        self, name: str, types: list[object] | None = None, *args: object
    ) -> int:
        result: object = ctypes.c_uint64

        if name in {
            "echo_record_field_count_get",
            "echo_record_span_count_get",
            "echo_binding_is_worker",
            "echo_binding_record_truncated_get",
        }:
            result = ctypes.c_ubyte
        elif name in {
            "echo_record_level_get",
            "echo_system_level_get",
            "echo_binding_message_log",
        }:
            result = ctypes.c_int
        elif name in {
            "echo_binding_abi_version",
            "echo_binding_record_field_type_get",
            "echo_record_origin_line_get",
        }:
            result = ctypes.c_uint32

        return int(cast(int, self.call(name, result, types or [], *args)))

    def string(self, name: str, types: list[object], *args: object) -> str:
        value = cast(bytes | None, self.call(name, ctypes.c_char_p, types, *args))

        return value.decode("utf-8", errors="replace") if value else ""

    def check(self, name: str, types: list[object], *args: object) -> None:
        error = self.call(name, ctypes.c_void_p, types, *args)
        code = self.integer("echo_binding_error_code", [ctypes.c_void_p], error)

        if code:
            message = self.string(
                "echo_binding_error_message", [ctypes.c_void_p], error
            )

            raise EchoError(f"{message} [code=0x{code:016x}]")

    def record(self, handle: int) -> Record:
        pointer = ctypes.c_void_p
        index_type = ctypes.c_uint8
        fields: dict[str, FieldValue] = {}
        count = self.integer("echo_record_field_count_get", [pointer], handle)

        for index in range(count):
            arguments: list[object] = [pointer, index_type]
            key = self.string(
                "echo_binding_record_field_key_get", arguments, handle, index
            )
            kind = self.integer(
                "echo_binding_record_field_type_get", arguments, handle, index
            )

            if kind == 0:
                value: FieldValue = self.string(
                    "echo_binding_record_field_text_get", arguments, handle, index
                )
            elif kind == 1:
                value = cast(
                    int,
                    self.call(
                        "echo_binding_record_field_int_get",
                        ctypes.c_int64,
                        arguments,
                        handle,
                        index,
                    ),
                )
            elif kind == 3:
                value = cast(
                    float,
                    self.call(
                        "echo_binding_record_field_real_get",
                        ctypes.c_double,
                        arguments,
                        handle,
                        index,
                    ),
                )
            else:
                number = self.integer(
                    "echo_binding_record_field_uint_get", arguments, handle, index
                )
                value = bool(number) if kind == 4 else number

            fields[key] = value

        span_count = self.integer("echo_record_span_count_get", [pointer], handle)
        spans = tuple(
            self.string("echo_record_span_get", [pointer, index_type], handle, index)
            for index in range(span_count)
        )

        return Record(
            level=Level(self.integer("echo_record_level_get", [pointer], handle)),
            message=self.string("echo_record_message_get", [pointer], handle),
            system=self.string("echo_record_system_label_get", [pointer], handle),
            timestamp_ns=self.integer(
                "echo_binding_record_time_get", [pointer, ctypes.c_ubyte], handle, 0
            ),
            monotonic_ns=self.integer(
                "echo_binding_record_time_get", [pointer, ctypes.c_ubyte], handle, 1
            ),
            origin_file=self.string("echo_record_origin_file_get", [pointer], handle),
            origin_line=self.integer("echo_record_origin_line_get", [pointer], handle),
            spans=spans,
            fields=fields,
            truncated=bool(
                self.integer("echo_binding_record_truncated_get", [pointer], handle)
            ),
        )

    def field(self, handle: ctypes.c_void_p, key: str, value: FieldValue) -> None:
        signed = 0
        unsigned = 0
        real = 0.0
        encoded = b""

        if isinstance(value, bool):
            kind = 4
            unsigned = int(value)
        elif isinstance(value, int):
            if not -(1 << 63) <= value < (1 << 64):
                raise ValueError("Integer fields must fit int64 or uint64")

            kind = 1 if value < (1 << 63) else 2
            signed = value if kind == 1 else 0
            unsigned = value if kind == 2 else 0
        elif isinstance(value, float):
            kind = 3
            real = value
        else:
            kind = 0
            encoded = text(value)

        self.check(
            "echo_binding_context_field_set",
            [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_uint32,
                ctypes.c_char_p,
                ctypes.c_int64,
                ctypes.c_uint64,
                ctypes.c_double,
            ],
            handle,
            text(key),
            kind,
            encoded,
            signed,
            unsigned,
            real,
        )
