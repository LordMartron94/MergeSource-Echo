#include "e_internal.h"
#include "../echo_binding.h"

typedef struct EchoBindingSink {
  EchoBindingSubmitFunction *submit;
  EchoBindingFlushFunction  *flush;
} EchoBindingSink;

uint32 echo_binding_abi_version(void) {
  return 1;
}

uint64 echo_binding_error_code(const NexusError *error) {
  return error == NEXUS_PROGRAM_ERROR_SUCCESS() ? 0 : (error != NULL ? error->code : (uint64)-1);
}

const char *echo_binding_error_message(const NexusError *error) {
  return error != NULL && error->message != NULL ? error->message : "Echo operation failed";
}

NexusError *echo_binding_runtime_create(uint64 capacity, uint32 policy, EchoRuntime **out_runtime) {
  EchoRuntimeConfiguration configuration;

  if (capacity == 0 || capacity > (uint64)((uint_large)-1) || policy > (uint32)EQSP_DROP_NEWEST) {
    return e_echo_error(GLOBAL_ECHO_ERROR_RUNTIME_CAPACITY, "Invalid binding runtime configuration");
  }

  configuration.queue_capacity    = (uint_large)capacity;
  configuration.saturation_policy = (EchoQueueSaturationPolicy)policy;

  return echo_runtime_create(&configuration, out_runtime);
}

boolean echo_binding_is_worker(EchoRuntime *runtime) {
  return runtime != NULL && e_worker_runtime == runtime;
}

uint64 echo_binding_limit_get(uint32 index) {
  static const uint64 limits[] = {ECHO_MESSAGE_LENGTH_MAX, ECHO_ORIGIN_FILE_LENGTH_MAX, ECHO_SYSTEM_LABEL_LENGTH_MAX, ECHO_SPAN_LENGTH_MAX,
                                  ECHO_SPAN_COUNT_MAX,     ECHO_FIELD_KEY_LENGTH_MAX,   ECHO_FIELD_STRING_LENGTH_MAX, ECHO_FIELD_COUNT_MAX};

  return index < NEXUS_ARRAY_SIZE_ELEMENTS(limits) ? limits[index] : 0;
}

uint64 echo_binding_record_time_get(const EchoRecord *record, boolean monotonic) {
  return monotonic != FALSE ? echo_record_monotonic_timestamp_get(record).time : echo_record_timestamp_get(record).time;
}

boolean echo_binding_record_truncated_get(const EchoRecord *record) {
  return record != NULL ? record->truncated : FALSE;
}

NexusError *echo_binding_context_field_set(EchoContext *context, const char *key, uint32 type, const char *text, int64 signed_value,
                                           uint64 unsigned_value, double real_value) {
  EchoField field;

  if (type > (uint32)EFT_BOOLEAN) {
    return e_echo_error(GLOBAL_ECHO_ERROR_RUNTIME_STATE, "Invalid field kind");
  }

  field.key  = key;
  field.type = (EchoFieldType)type;

  switch (field.type) {
  case EFT_STRING:
    field.value.string_value = text;
    break;

  case EFT_INT64:
    field.value.int64_value = signed_value;
    break;

  case EFT_UINT64:
    field.value.uint64_value = unsigned_value;
    break;

  case EFT_FLOAT:
    field.value.float_value = (f_real)real_value;
    break;

  case EFT_BOOLEAN:
    field.value.boolean_value = unsigned_value != 0;
    break;
  }

  return echo_context_field_set(context, field);
}

uint32 echo_binding_record_field_type_get(const EchoRecord *record, uint8 index) {
  return record != NULL && index < record->field_count ? (uint32)record->fields[index].type : (uint32)-1;
}

const char *echo_binding_record_field_key_get(const EchoRecord *record, uint8 index) {
  return record != NULL && index < record->field_count ? record->fields[index].key : "";
}

const char *echo_binding_record_field_text_get(const EchoRecord *record, uint8 index) {
  return echo_binding_record_field_type_get(record, index) == (uint32)EFT_STRING ? record->fields[index].value.string_value : "";
}

int64 echo_binding_record_field_int_get(const EchoRecord *record, uint8 index) {
  return echo_binding_record_field_type_get(record, index) == (uint32)EFT_INT64 ? record->fields[index].value.int64_value : 0;
}

uint64 echo_binding_record_field_uint_get(const EchoRecord *record, uint8 index) {
  uint32 type;

  type = echo_binding_record_field_type_get(record, index);

  if (type == (uint32)EFT_BOOLEAN) {
    return record->fields[index].value.boolean_value;
  }

  return type == (uint32)EFT_UINT64 ? record->fields[index].value.uint64_value : 0;
}

double echo_binding_record_field_real_get(const EchoRecord *record, uint8 index) {
  return echo_binding_record_field_type_get(record, index) == (uint32)EFT_FLOAT ? (double)record->fields[index].value.float_value : 0.0;
}

EchoLogOutcome echo_binding_message_log(EchoContext *context, uint32 level, const char *file, uint32 line, const char *message) {
  if (context == NULL || level >= (uint32)ELL_COUNT || file == NULL || message == NULL) {
    return ELO_SILENCED_CLOSED;
  }

  return echo_message_log_at(context, (EchoLogLevel)level, file, line, "%s", message);
}

static NexusError *e_binding_submit(const EchoRecord *record, void *user_data) {
  EchoBindingSink *sink;

  sink = (EchoBindingSink *)user_data;

  return sink->submit(record) == 0 ? NEXUS_PROGRAM_ERROR_SUCCESS() : e_echo_error(GLOBAL_ECHO_ERROR_SINK_INVALID, "Python sink callback failed");
}

static NexusError *e_binding_flush(void *user_data) {
  EchoBindingSink *sink;

  sink = (EchoBindingSink *)user_data;

  return sink->flush() == 0 ? NEXUS_PROGRAM_ERROR_SUCCESS() : e_echo_error(GLOBAL_ECHO_ERROR_SINK_INVALID, "Python flush callback failed");
}

static void e_binding_destroy(void *user_data) {
  nexus_memory_deallocate(user_data);
}

NexusError *echo_binding_sink_create(EchoBindingSubmitFunction *submit, EchoBindingFlushFunction *flush, EchoFilterFunction *filter,
                                     EchoSink **out_sink) {
  EchoBindingSink            *sink;
  EchoCustomSinkConfiguration configuration;
  NexusError                 *error;

  if (submit == NULL || flush == NULL || out_sink == NULL) {
    return e_echo_error(GLOBAL_ECHO_ERROR_SINK_INVALID, "Binding sink callbacks are required");
  }

  sink = (EchoBindingSink *)nexus_memory_allocate(NEXUS_SIZEOF(*sink));

  if (sink == NULL) {
    return e_echo_error(GLOBAL_ECHO_ERROR_SINK_INVALID, "Cannot allocate binding sink");
  }

  sink->submit = submit;
  sink->flush  = flush;

  configuration.filter           = filter;
  configuration.filter_user_data = NULL;
  configuration.submit           = e_binding_submit;
  configuration.flush            = e_binding_flush;
  configuration.destroy          = e_binding_destroy;
  configuration.user_data        = sink;

  error = echo_sink_custom_create(&configuration, out_sink);

  if (error != NEXUS_PROGRAM_ERROR_SUCCESS()) {
    nexus_memory_deallocate(sink);
  }

  return error;
}
