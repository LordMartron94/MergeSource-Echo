# Runtime filter changes race with logging

Status: needs-triage

Reproduced on 2026-12-22 with Echo `fcfe035` and Nexus `54e47f7`, on Linux. Found by an API-friction pilot.

## Expected

A caller reads `filter_set`, log, `filter_disable` as a scope: the filter
applies to records logged between the two, and not to records logged before.
Once `filter_set` or `filter_disable` returns, the old filter is no longer
running, so its `user_data` can be released. `echo.h` says the filter is
borrowed and "must remain valid until replaced or the runtime is destroyed".

## Actual

The filter is read by the worker when it dispatches a record, not when the
record is logged, and replacing it does not wait for a running call:

```
A: filter set, log, disable
  delivered: busy
  delivered: noise logged while filtered      <- should have been filtered
flush -> success.
B: log, then filter set
  delivered: busy                             <- record logged before the filter was dropped
flush -> success.
C: disable while the filter is running
  old filter still running after disable returned: 1
  its user_data now reads: -1
  delivered: x
flush -> success.
```

(The `<-` remarks are added here.) The program holds the worker with sleeps, so
the outcome was the same in three runs.

## How much of this is a bug

- A and B match the header's wording, "takes effect for records not yet
  dispatched". They are surprising, and differ from level changes, which act on
  the producer side, but may be intended. A `flush` before each change avoids
  them.
- C is the defect: the header's lifetime rule lets the caller release
  `user_data` once the filter is replaced, while the worker may still be using
  it. With freed memory this is a use-after-free.

## Not reproduced

`echo_sink_enabled_set` is documented the same way and is also read by the
worker at dispatch (`e_record_dispatch` in `src/e_message.c`), so A and B
should apply to it too.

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
static volatile int entered, released;
static int gate_on = 1;
static NexusError *submit(const EchoRecord *r, void *u) {
  (void)u;
  if (gate_on) { gate_on = 0; usleep(100000); }  /* keep the worker busy */
  printf("  delivered: %s\n", echo_record_message_get(r));
  return NEXUS_PROGRAM_ERROR_SUCCESS();
}
static boolean drop_noise(const EchoRecord *r, void *u) {
  (void)u;
  return echo_record_message_get(r)[0] != 'n';
}
static boolean slow_filter(const EchoRecord *r, void *u) {
  (void)r;
  entered = 1;
  usleep(100000);
  printf("  old filter still running after disable returned: %d\n", released);
  printf("  its user_data now reads: %d\n", *(int *)u);
  return TRUE;
}
int main(void) {
  int data = 42;
  if (setup(submit)) return 1;
  printf("A: filter set, log, disable\n");
  echo_info(context, "busy");
  OK(echo_runtime_filter_set(runtime, drop_noise, NULL));
  echo_info(context, "noise logged while filtered");
  OK(echo_runtime_filter_disable(runtime));
  show("flush", echo_runtime_flush(runtime));
  printf("B: log, then filter set\n");
  gate_on = 1;
  echo_info(context, "busy");
  echo_info(context, "noise logged before the filter");
  OK(echo_runtime_filter_set(runtime, drop_noise, NULL));
  show("flush", echo_runtime_flush(runtime));
  printf("C: disable while the filter is running\n");
  OK(echo_runtime_filter_set(runtime, slow_filter, &data));
  echo_info(context, "x");
  while (!entered) usleep(1000);
  OK(echo_runtime_filter_disable(runtime));
  released = 1; data = -1; /* caller treats user_data as released */
  show("flush", echo_runtime_flush(runtime));
  return 0;
}
```
