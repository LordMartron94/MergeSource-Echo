# Runs one example and requires both a zero exit status and the expected output:
# CTest's PASS_REGULAR_EXPRESSION alone would ignore the exit status.
execute_process(COMMAND "${EXAMPLE}" RESULT_VARIABLE status OUTPUT_VARIABLE output)
message("${output}")

if(NOT status STREQUAL "0")
    message(FATAL_ERROR "${EXAMPLE} exited with ${status}")
endif()

if(NOT output MATCHES "${EXPECTED}")
    message(FATAL_ERROR "${EXAMPLE} output does not match ${EXPECTED}")
endif()
