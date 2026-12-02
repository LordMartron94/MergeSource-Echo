# Echo Python bindings

This package calls the Echo C library through `ctypes`. It contains no logging
queue or worker of its own. Python and native producers can use the same
`EchoRuntime`, systems, contexts, filters, sinks, and statistics.

Requires Python 3.12 or newer and a matching native Echo build. Installing the
package does not build or bundle a second copy of Echo or Nexus.

## Build and run

From a host project that builds Echo (MergeSource or Dockler Inventory):

```sh
cmake -S . -B build/Debug -DCMAKE_BUILD_TYPE=Debug
cmake --build build/Debug --target echo --parallel 2
```

Install `libs/echo/python` in the host's Python environment. In Dockler Inventory,
`uv sync` does this through the local dependency declared in its `pyproject.toml`.
The binding finds the nearest host's `build/Debug/lib` directory. For other build
locations, pass `Runtime(library_path=...)` or set `ECHO_LIBRARY` to `libecho.so`,
`libecho.dylib`, or `echo.dll` as appropriate.

```python
from echo import Level, Runtime, TerminalSink

with Runtime(sinks=[TerminalSink()]) as runtime:
    application = runtime.system("inventory", level=Level.INFO)

    with application.context(service="api") as log:
        log.info("Starting on port %d", 8080)

        with log.span("request", request_id="abc123") as request:
            request.notice("Accepted")

    runtime.flush()
```

`TerminalSink`, `FileSink`, `RotatingFileSink`, and `CallbackSink` are Python
presentation/I/O adapters registered as custom sinks with the native runtime.
They receive records from C and Python producers on Echo's one C worker.
Native sinks registered by a C consumer participate in that same pipeline.
`EchoHandler(context)` forwards standard-library logging into it as well.

## Ownership and the native boundary

Python owns runtimes it creates. `Runtime.close()` stops new Python operations,
waits for active operations and borrowed handles, drains the C worker, releases
contexts, destroys the runtime, and closes Python sinks. It is idempotent and
retains its first shutdown error. Always use a context manager or explicit close;
cleanup does not depend on garbage collection or interpreter shutdown.

Use scoped handles when invoking a native consumer:

```python
with log.borrow_native() as context_pointer:
    native_consumer(context_pointer)
```

The consumer receives the actual `EchoContext *`, not a Python object or a copied
structure. `runtime.borrow_native()` similarly lends `EchoRuntime *`, including
before startup to let native code register sinks. A borrower must not free a
handle or retain it after the scope exits. Long-running native jobs must stay
inside that scope until their threads stop using the handle. All consumers must
link to the same loaded shared Echo/Nexus build; do not embed independent static
copies. Closing the runtime from inside a borrowed operation is rejected.

Opaque runtime/context layouts stay private to C. `echo_binding.h` supplies
versioned, fixed-width helpers and a non-variadic message entry point. The
binding does not reproduce Nexus structures, compiler-dependent floats, or
runtime layouts in Python.

`ctypes.CDLL` releases the GIL while native operations block. Python callbacks
retain strong references until the worker has joined; callback failures never
escape across the C boundary and are reported by flush/close. Calling flush,
close, or context destruction from an Echo worker callback is rejected. Recursive
logging from that worker is silenced by Echo C.

## Migration from Echo Python

The separate `MergeSource-Echo-Python` implementation is replaced by this package.
The import remains `echo`; install this package in place of the old one.

Levels, context managers, immutable `bind()`/`span()` contexts, sink adapters,
and the standard logging handler remain available. Native limits are queried
from the loaded library rather than configured by a Python `Limits` object.
String capacities count UTF-8 bytes including their terminator. Oversized bound
fields/spans are rejected; message truncation and queue outcomes come from C.
Fields support strings, signed/unsigned 64-bit integers, native floats, and
booleans; `None` is not a native field kind. Per-call fields override bound
fields by creating a temporary native context.

Records retain C's file/line provenance, timestamps, fields, and spans. C has no
function-name field, so `Record.origin_function` is empty. Error retention,
filtering, counters, and backpressure follow Echo C's behavior. In particular,
native sink errors remain visible on subsequent barriers and shutdown.

## Verification

From the host project, with the binding installed:

```sh
cmake --build build/Debug --target echo_tests echo_python_probe --parallel 2
ctest --test-dir build/Debug -R '^echo_tests$' --output-on-failure
python -m unittest discover -s libs/echo/python/tests -v
```

The native probe verifies both directions: Python and C producers reach both a
native sink and a Python sink through one shared runtime. Tests also cover
metadata, standard logging, concurrency, callback failures, and shutdown guards.

From MergeSource, run editor-matched diagnostics after Python changes:

```sh
python3 tools/scripts/check_python_lsp.py libs/echo/python libs/faustus/python
```

This uses the active Sublime Ruff and basedpyright configuration and processes
without changing editor tabs or buffers.
