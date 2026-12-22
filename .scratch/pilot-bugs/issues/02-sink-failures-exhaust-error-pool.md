# Repeated sink failures exhaust the Nexus error pool

Status: needs-triage

Reproduced on 2026-12-22 with Echo `fcfe035` and Nexus `54e47f7`, on Linux. Found by an API-friction pilot.

## Expected

A failing sink is counted and reported without affecting other error reporting.
Unrelated Echo (and Nexus) calls keep returning their own error codes.

## Actual

The custom sink contract asks for a real `NexusError *` per failed delivery.
Each takes a slot in Nexus's process-wide error pool (one slab of
`NEXUS_PROGRAM_ERROR_POOL_SLAB_SIZE`, 64 by default, which does not grow by
itself). After 200 failed deliveries, unrelated errors become the pool sentinel:

```
slabs=1
before: dotted label -> System labels cannot contain the hierarchy separator
flush -> delivery 1 failed
after: dotted label -> pool capacity exhausted.
is SYSTEM_INVALID=0
after: pop empty span stack -> pool capacity exhausted.
sink_failure_count=200
```

So code testing for a specific error code takes the wrong branch. `echo.h` does
not warn of this.

## Notes

- Nexus never frees single slots, only the whole pool on reset, so any error
  producer can fill it. What is particular to Echo is that sink failures happen
  on the worker thread, at logging rate, and Echo gives the caller no point at
  which a reset is known to be safe.
- Read from the source, not reproduced: Echo keeps the first failure in
  `worker_error` without calling `nexus_program_errors_pool_hold`, so a
  `nexus_program_errors_pool_reset` would leave that pointer referring to a slot
  that a later error can overwrite. Related to
  `01-sink-failure-never-clears.md`.

## How to reproduce

Build `echo` as described under “Dependencies and build” in `README.md`, then
compile the program below from that parent directory:

```sh
cc -std=gnu99 -DECHO_SYSTEM_LABEL_LENGTH_MAX=64 -isystem nexus \
  -isystem build/_deps/nexus_stb-src -isystem build/_deps/nexus_xxhash-src -Iecho \
  repro.c -o repro -Lbuild/echo -Lbuild/nexus -lecho -lnexus -Wl,-rpath,$PWD/build/echo:$PWD/build/nexus && ./repro
```

`repro.c`:

```c
#include <nexus.h>
#include <echo.h>
#include <stdio.h>
#include <unistd.h>

#define PROBE_ERROR_LIST(X, library, facility) X(PROBE_ERROR_DELIVERY, 0, 1, library, facility)
NEXUS_ERROR_FACILITY_DEFINE(ProbeError, NEXUS_PROGRAM_ERROR_LIBRARY_IDENTIFIER_CREATE('D', 'E', 'M', 'O'),
                            NEXUS_PROGRAM_ERROR_FACILITY_IDENTIFIER_CREATE('S', 'I', 'N', 'K'), PROBE_ERROR_LIST)

#define OK(call) do { NexusError *e_ = (call); if (!nexus_program_errors_is_error(e_, GLOBAL_NEXUS_ERROR_SUCCESS)) { printf("setup line %d: %s\n", __LINE__, e_->message); return 1; } } while (0)

static EchoRuntime *runtime;
static EchoSystem  *sys;
static EchoContext *context;
static EchoSink    *sink;

static void show(const char *what, NexusError *error) {
  printf("%s -> %s\n", what, error->message != NULL ? error->message : "(no message)");
}

static int setup(EchoSinkSubmitFunction *submit) {
  EchoCustomSinkConfiguration custom = {0};
  setvbuf(stdout, NULL, _IONBF, 0);
  custom.submit = submit;
  OK(echo_runtime_create(NULL, &runtime));
  OK(echo_runtime_system_register(runtime, "p", NULL, &sys));
  OK(echo_context_create(runtime, sys, &context));
  OK(echo_sink_custom_create(&custom, &sink));
  OK(echo_runtime_sink_register(runtime, sink));
  OK(echo_runtime_start(runtime));
  return 0;
}
static int n;
static NexusError *submit(const EchoRecord *r, void *u) {
  (void)r; (void)u;
  return NEXUS_PROGRAM_ERROR_FAILURE(GLOBAL_PROBE_ERROR_DELIVERY, "delivery %d failed", ++n);
}
int main(void) {
  EchoSystem *dotted; int i; EchoRuntimeStatistics s; NexusError *e;
  if (setup(submit)) return 1;
  printf("slabs=%lu\n", (unsigned long)nexus_program_errors_pool_slabs_get());
  show("before: dotted label", echo_runtime_system_register(runtime, "a.b", NULL, &dotted));
  for (i = 0; i < 200; i++) echo_error(context, "f %d", i);
  show("flush", echo_runtime_flush(runtime));
  e = echo_runtime_system_register(runtime, "a.b", NULL, &dotted);
  show("after: dotted label", e);
  printf("is SYSTEM_INVALID=%d\n", (int)nexus_program_errors_is_error(e, GLOBAL_ECHO_ERROR_SYSTEM_INVALID));
  show("after: pop empty span stack", echo_context_span_pop(context));
  OK(echo_runtime_statistics_get(runtime, &s));
  printf("sink_failure_count=%lu\n", (unsigned long)s.sink_failure_count);
  return 0;
}
```
