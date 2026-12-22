file(GLOB_RECURSE echo_sources CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/src/*.c"
)
add_library(echo SHARED ${echo_sources})
add_library(Echo::Echo ALIAS echo)
target_include_directories(echo PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}")
target_link_libraries(echo PRIVATE MergeSource::Options PUBLIC Nexus::Nexus)

# Preserve the archived workspace override in Echo and every ABI consumer.
target_compile_definitions(echo PUBLIC ECHO_SYSTEM_LABEL_LENGTH_MAX=64)

file(GLOB echo_test_sources CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/tests/*.c"
)
if(BUILD_TESTING AND echo_test_sources)
    add_executable(echo_tests ${echo_test_sources})
    target_link_libraries(echo_tests PRIVATE MergeSource::Options Echo::Echo)
    add_test(NAME echo_tests COMMAND echo_tests)
    set_tests_properties(echo_tests PROPERTIES TIMEOUT 15)
endif()

# Each example is built and run with the tests, against the public header only.
function(echo_example_add name expected)
    add_executable(echo_example_${name} "${CMAKE_CURRENT_SOURCE_DIR}/examples/${name}.c")
    target_link_libraries(echo_example_${name} PRIVATE MergeSource::Options Echo::Echo)
    add_test(NAME echo_example_${name} COMMAND "${CMAKE_COMMAND}" "-DEXAMPLE=$<TARGET_FILE:echo_example_${name}>" "-DEXPECTED=${expected}"
        -P "${CMAKE_CURRENT_SOURCE_DIR}/examples/check_example.cmake")
    set_tests_properties(echo_example_${name} PROPERTIES TIMEOUT 15)
endfunction()

if(BUILD_TESTING)
    echo_example_add(basic "INFO +\\] \\[server +\\].* - Listening on port 8080.*WARNING +\\].* - Disk is 91% full")
    echo_example_add(control
        "DEBUG server.network \\[accept\\] Read 512 bytes request=17 bytes=512\nERROR server.storage Write failed after 3 attempts\nattempted=3 admitted=2 level_silenced=1")
endif()
