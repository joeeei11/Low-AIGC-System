cmake_minimum_required(VERSION 3.16)
project(display_protocol_host_tests C)

enable_testing()

add_subdirectory(
    "${CMAKE_CURRENT_SOURCE_DIR}/../components/display_protocol"
    "${CMAKE_CURRENT_BINARY_DIR}/display_protocol"
)

add_executable(test_display_protocol
    test_display_protocol.c
)

target_link_libraries(test_display_protocol PRIVATE display_protocol)
target_compile_features(test_display_protocol PRIVATE c_std_99)
target_compile_definitions(test_display_protocol PRIVATE
    PROTOCOL_EXAMPLES_DIR="${CMAKE_CURRENT_SOURCE_DIR}/../../protocol/examples"
)

if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(test_display_protocol PRIVATE -Wall -Wextra -Werror)
endif()

add_test(NAME display_protocol_host_tests
         COMMAND test_display_protocol
         WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
