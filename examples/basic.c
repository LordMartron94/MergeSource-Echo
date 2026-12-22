/*
The common case: log to the terminal from one system.

Echo's lifecycle is create, register (systems, contexts, sinks), start, log, close, destroy. Sinks can only be registered before the start.
*/
#include <nexus.h>

#include <echo.h>

static void example_check(NexusError *error) {
  if (error != NEXUS_PROGRAM_ERROR_SUCCESS())
    NEXUS_PROGRAM_PANIC_ERROR(error);
}

int main(void) {
  EchoRuntime *runtime;
  EchoSystem  *system;
  EchoContext *context;
  EchoSink    *sink;

  /* NULL selects echo_runtime_configuration_default(). */
  example_check(echo_runtime_create(NULL, &runtime));
  example_check(echo_runtime_system_register(runtime, "server", NULL, &system));
  example_check(echo_context_create(runtime, system, &context));

  /* The runtime owns a registered sink and releases it in echo_runtime_destroy. */
  example_check(echo_sink_simple_terminal_create(NULL, NULL, NTP_MILLI_SECOND, &sink));
  example_check(echo_runtime_sink_register(runtime, sink));

  example_check(echo_runtime_start(runtime));

  (void)echo_info(context, "Listening on port %u", 8080U);
  (void)echo_warning(context, "Disk is %u%% full", 91U);

  /* Close writes out everything logged so far; contexts must be destroyed before the runtime is. */
  example_check(echo_runtime_close(runtime));
  echo_context_destroy(context);
  echo_runtime_destroy(runtime);

  return 0;
}
