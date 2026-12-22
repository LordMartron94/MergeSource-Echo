# A sink failure never clears from flush or close

Status: needs-triage

Reproduced on 2026-12-22 with Echo `fcfe035` and Nexus `54e47f7`, on Linux. Found by an API-friction pilot.

## Expected

`echo.h` says `echo_runtime_flush` "returns the first sink failure observed
since the previous flush or close, if any". After one failed delivery has been
reported, a flush with no new failure should return success.
`echo_runtime_close` is documented to return "the first sink or worker failure
observed during shutdown".

## Actual

One failed delivery is returned by every later flush and by close, for the life
of the runtime:

```
flush 1 -> delivery 1 failed
flush 2 -> delivery 1 failed
flush 3 (nothing logged) -> delivery 1 failed
close -> delivery 1 failed
close again -> delivery 1 failed
```

A caller cannot tell a sink that is still broken from one that failed once, and
later, different failures are never returned.

## Where

`src/e_runtime.c`: `e_runtime_worker_set_error` stores `worker_error` only
while it is NULL, and nothing sets it back to NULL. `e_runtime_submit_barrier`
(flush) and `echo_runtime_close` return it.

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
  if (++n == 1) return NEXUS_PROGRAM_ERROR_FAILURE(GLOBAL_PROBE_ERROR_DELIVERY, "delivery %d failed", n);
  return NEXUS_PROGRAM_ERROR_SUCCESS();
}
int main(void) {
  if (setup(submit)) return 1;
  echo_info(context, "a");
  show("flush 1", echo_runtime_flush(runtime));
  echo_info(context, "b");
  show("flush 2", echo_runtime_flush(runtime));
  show("flush 3 (nothing logged)", echo_runtime_flush(runtime));
  show("close", echo_runtime_close(runtime));
  show("close again", echo_runtime_close(runtime));
  return 0;
}
```
