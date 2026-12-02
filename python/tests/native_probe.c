#include <echo.h>
#include <echo_binding.h>

static uint64 probe_count;

extern void        echo_python_probe_log(EchoContext *context);
extern NexusError *echo_python_probe_sink_register(EchoRuntime *runtime);
extern uint64      echo_python_probe_count(void);

static NexusError *probe_submit(const EchoRecord *record, void *user_data) {
  (void)record;
  (void)user_data;

  probe_count++;

  return NEXUS_PROGRAM_ERROR_SUCCESS();
}

void echo_python_probe_log(EchoContext *context) {
  echo_info(context, "%s", "native producer");
}

NexusError *echo_python_probe_sink_register(EchoRuntime *runtime) {
  EchoCustomSinkConfiguration configuration;
  EchoSink                   *sink;
  NexusError                 *error;

  probe_count                    = 0;
  configuration.filter           = NULL;
  configuration.filter_user_data = NULL;
  configuration.submit           = probe_submit;
  configuration.flush            = NULL;
  configuration.destroy          = NULL;
  configuration.user_data        = NULL;

  error = echo_sink_custom_create(&configuration, &sink);

  if (error != NEXUS_PROGRAM_ERROR_SUCCESS()) {
    return error;
  }

  error = echo_runtime_sink_register(runtime, sink);

  if (error != NEXUS_PROGRAM_ERROR_SUCCESS()) {
    echo_sink_destroy(sink);
  }

  return error;
}

uint64 echo_python_probe_count(void) {
  return probe_count;
}
