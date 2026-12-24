# Echo

[Architecture decision index](docs/ADR-INDEX.md)

Some of the implementation in this library is LLM-generated. Echo is reused
as a foundational logging core rather than rewritten from scratch.

Echo is an asynchronous logging library. Producers copy a
bounded record into a Nexus channel; one worker performs filtering, sink
presentation, and terminal/file I/O. Runtime and sink registries grow
geometrically, so registering a sink does not depend on a compile-time sink
count.

The public API is in `echo.h`. Function-styled macros such as `echo_info` and
`echo_error` capture the call site and expand to the explicit provenance
function. Formatting happens on the producer thread; presentation and I/O
happen on Echo's worker thread.

The normal lifecycle is:

1. create a runtime with `echo_runtime_create`;
2. register systems, contexts, and sinks;
3. call `echo_runtime_start`;
4. log through `echo_trace`, `echo_debug`, `echo_info`, `echo_notice`,
   `echo_warning`, `echo_error`, or `echo_critical`;
5. flush or close, then destroy the runtime.

## Examples

Both are built with the tests and run under CTest, which checks their output.

- [`examples/basic.c`](examples/basic.c): the common case, logging to the
  terminal from one system.
- [`examples/control.c`](examples/control.c): a bounded lossy queue, a system
  tree with its own levels, spans, fields, a custom sink and statistics.

After the [dependency setup and build](#dependencies-and-build), run them again
from that parent directory, the one holding `echo` and `nexus`:

```sh
ctest --test-dir build --output-on-failure -R '^echo_example_'
```

The default queue policy blocks when full. `EQSP_DROP_NEWEST` is available for
applications that explicitly accept lossy ordinary logging; error and critical
records remain blocking.

Echo was restored from snapshot `29d1610f7960ec1995554988ffff61a59d203174`.
The active build uses CMake. The repository retains `echo.helm` for reference.

## Dependencies and build

On Debian 12, run `sudo apt install build-essential cmake git libssl-dev`.
Other Linux systems need C and C++ compilers, CMake 3.20+, Git and OpenSSL 3
development files. Nexus fetches stb, xxHash, BLAKE3 and Argon2 during
configuration.

Start in a new directory containing this checkout named `echo`.
Clone the dependencies beside it.

```sh
git clone --branch public https://github.com/LordMartron94/MergeSource-Nexus.git nexus
```

Save this as `CMakeLists.txt` in the same parent directory.

```cmake
cmake_minimum_required(VERSION 3.20)
project(BuildEcho LANGUAGES C)
include(CTest)
add_subdirectory(nexus)
add_subdirectory(echo)
```

Build from that parent directory.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel 2 --target echo
cmake --build build --parallel 2 --target echo_tests echo_example_basic echo_example_control
ctest --test-dir build --output-on-failure -R '^echo_(tests|example_.*)$'
```

Link `Echo::Echo` to inherit Nexus and the 64-character system label capacity.

## API reference

The [API reference](docs/api/README.md) is generated from the public headers. To read it in a browser, run
this from the Echo directory and open the address it prints. It needs Python 3.9 or later and no packages.

```sh
python3 docs/api/serve.py
```
