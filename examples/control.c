/*
Finer control than basic.c: a bounded lossy queue, a system tree with its own levels, spans, structured fields, a custom sink and the statistics.
*/
#include <nexus.h>

#include <echo.h>

static void example_check(NexusError *error) {
  if (error != NEXUS_PROGRAM_ERROR_SUCCESS())
    NEXUS_PROGRAM_PANIC_ERROR(error);
}

/* One line per record: level, system, spans, message, fields. It runs on Echo's worker thread, and a returned error is counted by the runtime. */
static NexusError *example_submit(const EchoRecord *record, void *user_data) {
  NexusError *error;
  EchoField   field;
  uint8       i;

  (void)user_data;

  error = nexus_stdio_stdout_write_formatted("%s %s", echo_log_level_label_get(echo_record_level_get(record)), echo_record_system_label_get(record));

  for (i = 0; error == NEXUS_PROGRAM_ERROR_SUCCESS() && i < echo_record_span_count_get(record); i++) {
    error = nexus_stdio_stdout_write_formatted(" [%s]", echo_record_span_get(record, i));
  }

  if (error == NEXUS_PROGRAM_ERROR_SUCCESS())
    error = nexus_stdio_stdout_write_formatted(" %s", echo_record_message_get(record));

  for (i = 0; error == NEXUS_PROGRAM_ERROR_SUCCESS() && i < echo_record_field_count_get(record); i++) {
    if (echo_record_field_get(record, i, &field) == FALSE)
      continue;

    if (field.type == EFT_STRING)
      error = nexus_stdio_stdout_write_formatted(" %s=%s", field.key, field.value.string_value);
    else if (field.type == EFT_INT64)
      error = nexus_stdio_stdout_write_formatted(" %s=%lld", field.key, (long long)field.value.int64_value);
    else if (field.type == EFT_UINT64)
      error = nexus_stdio_stdout_write_formatted(" %s=%llu", field.key, (unsigned long long)field.value.uint64_value);
    else if (field.type == EFT_FLOAT)
      error = nexus_stdio_stdout_write_formatted(" %s=%f", field.key, (double)field.value.float_value);
    else
      error = nexus_stdio_stdout_write_formatted(" %s=%s", field.key, field.value.boolean_value != FALSE ? "true" : "false");
  }

  if (error == NEXUS_PROGRAM_ERROR_SUCCESS())
    error = nexus_stdio_stdout_write_cstring("\n");

  return error;
}

static NexusError *example_flush(void *user_data) {
  (void)user_data;

  return nexus_stdio_stdout_flush();
}

int main(void) {
  EchoRuntimeConfiguration    configuration;
  EchoCustomSinkConfiguration sink_configuration;
  EchoRuntimeStatistics       statistics;
  EchoRuntime                *runtime;
  EchoSystem                 *server;
  EchoSystem                 *network;
  EchoSystem                 *storage;
  EchoContext                *network_context;
  EchoContext                *storage_context;
  EchoSink                   *sink;
  EchoField                   bytes;

  /* Never block a producer on a full queue for WARNING and below; ERROR and CRITICAL still wait for room. */
  configuration                   = echo_runtime_configuration_default();
  configuration.queue_capacity    = 64;
  configuration.saturation_policy = EQSP_DROP_NEWEST;
  example_check(echo_runtime_create(&configuration, &runtime));

  /* A level change reaches the systems registered below at that moment, so register the tree first. */
  example_check(echo_runtime_system_register(runtime, "server", NULL, &server));
  example_check(echo_runtime_system_register(runtime, "network", server, &network));
  example_check(echo_runtime_system_register(runtime, "storage", server, &storage));
  example_check(echo_system_level_set(server, ELL_INFO, ESLP_OVERRIDE));
  example_check(echo_system_level_set(network, ELL_DEBUG, ESLP_OVERRIDE));

  /* A context belongs to one system and carries its own spans and fields. */
  example_check(echo_context_create(runtime, network, &network_context));
  example_check(echo_context_create(runtime, storage, &storage_context));

  sink_configuration.filter           = NULL;
  sink_configuration.filter_user_data = NULL;
  sink_configuration.submit           = example_submit;
  sink_configuration.flush            = example_flush;
  sink_configuration.destroy          = NULL;
  sink_configuration.user_data        = NULL;
  example_check(echo_sink_custom_create(&sink_configuration, &sink));
  example_check(echo_runtime_sink_register(runtime, sink));

  example_check(echo_runtime_start(runtime));

  /* The span and the context field stay on every record until removed; the bytes field is for this call only. */
  example_check(echo_context_span_push(network_context, "accept"));
  example_check(echo_context_field_set(network_context, echo_field_uint64_create("request", 17)));

  bytes = echo_field_uint64_create("bytes", 512);
  (void)echo_message_log_fields_at(network_context, ELL_DEBUG, __FILE__, (uint32)__LINE__, &bytes, 1, "Read %u bytes", 512U);

  example_check(echo_context_span_pop(network_context));
  (void)echo_context_field_remove(network_context, "request");

  /* storage inherits INFO, so the first of these is silenced before its message is formatted. */
  (void)echo_debug(storage_context, "Cache miss for key %u", 42U);
  (void)echo_error(storage_context, "Write failed after %u attempts", 3U);

  /* Flush returns once the sink has seen everything above. */
  example_check(echo_runtime_flush(runtime));
  example_check(echo_runtime_statistics_get(runtime, &statistics));
  example_check(nexus_stdio_stdout_write_formatted("attempted=%llu admitted=%llu level_silenced=%llu\n",
                                                   (unsigned long long)statistics.attempted_count, (unsigned long long)statistics.admitted_count,
                                                   (unsigned long long)statistics.level_silenced_count));

  example_check(echo_runtime_close(runtime));
  echo_context_destroy(network_context);
  echo_context_destroy(storage_context);
  echo_runtime_destroy(runtime);

  return 0;
}
