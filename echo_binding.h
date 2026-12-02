/* Fixed-width, non-variadic helpers for language bindings. All handles belong
   to this loaded Echo library. No Python headers or runtime are required. */
#pragma once

#include "echo.h"

typedef uint32 EchoBindingSubmitFunction(const EchoRecord *record);
typedef uint32 EchoBindingFlushFunction(void);

extern uint32         echo_binding_abi_version(void);
extern uint64         echo_binding_error_code(const NexusError *error);
extern const char    *echo_binding_error_message(const NexusError *error);
extern NexusError    *echo_binding_runtime_create(uint64 capacity, uint32 policy, EchoRuntime **out_runtime);
extern boolean        echo_binding_is_worker(EchoRuntime *runtime);
extern uint64         echo_binding_limit_get(uint32 index);
extern uint64         echo_binding_record_time_get(const EchoRecord *record, boolean monotonic);
extern boolean        echo_binding_record_truncated_get(const EchoRecord *record);
extern NexusError    *echo_binding_context_field_set(EchoContext *context, const char *key, uint32 type, const char *text, int64 signed_value,
                                                     uint64 unsigned_value, double real_value);
extern uint32         echo_binding_record_field_type_get(const EchoRecord *record, uint8 index);
extern const char    *echo_binding_record_field_key_get(const EchoRecord *record, uint8 index);
extern const char    *echo_binding_record_field_text_get(const EchoRecord *record, uint8 index);
extern int64          echo_binding_record_field_int_get(const EchoRecord *record, uint8 index);
extern uint64         echo_binding_record_field_uint_get(const EchoRecord *record, uint8 index);
extern double         echo_binding_record_field_real_get(const EchoRecord *record, uint8 index);
extern EchoLogOutcome echo_binding_message_log(EchoContext *context, uint32 level, const char *file, uint32 line, const char *message);
extern NexusError    *echo_binding_sink_create(EchoBindingSubmitFunction *submit, EchoBindingFlushFunction *flush, EchoFilterFunction *filter,
                                               EchoSink **out_sink);
