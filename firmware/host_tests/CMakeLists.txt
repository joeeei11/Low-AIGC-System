cmake_minimum_required(VERSION 3.16)
project(display_firmware_host_tests C)

enable_testing()

add_subdirectory(
    "${CMAKE_CURRENT_SOURCE_DIR}/../components/display_protocol"
    "${CMAKE_CURRENT_BINARY_DIR}/display_protocol"
)

add_subdirectory(
    "${CMAKE_CURRENT_SOURCE_DIR}/../components/transport"
    "${CMAKE_CURRENT_BINARY_DIR}/transport"
)

add_subdirectory(
    "${CMAKE_CURRENT_SOURCE_DIR}/../components/ui"
    "${CMAKE_CURRENT_BINARY_DIR}/ui"
)

# 1. Pure-C JSON-Lines protocol & state machine tests (Ticket 08)
add_executable(test_display_protocol
    test_display_protocol.c
)
target_link_libraries(test_display_protocol PRIVATE display_protocol)
target_compile_features(test_display_protocol PRIVATE c_std_99)
target_compile_definitions(test_display_protocol PRIVATE
    PROTOCOL_EXAMPLES_DIR="${CMAKE_CURRENT_SOURCE_DIR}/../../protocol/examples"
)

# 2. Transport abstraction, loopback ring buffer & protocol bridge tests (Ticket 09)
add_executable(test_transport_bridge
    test_transport_bridge.c
)
target_link_libraries(test_transport_bridge PRIVATE display_transport display_protocol)
target_compile_features(test_transport_bridge PRIVATE c_std_99)

# 3. UI view-model presenter & Flash Chinese subset font coverage tests (Ticket 09)
add_executable(test_ui_model
    test_ui_model.c
)
target_link_libraries(test_ui_model PRIVATE display_ui_host display_protocol)
target_compile_features(test_ui_model PRIVATE c_std_99)

if(UNIX)
    target_link_libraries(test_display_protocol PRIVATE m)
    target_link_libraries(test_transport_bridge PRIVATE m)
endif()

if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(test_display_protocol PRIVATE -Wall -Wextra -Werror)
    target_compile_options(test_transport_bridge PRIVATE -Wall -Wextra -Werror)
    target_compile_options(test_ui_model PRIVATE -Wall -Wextra -Werror)
endif()

add_test(NAME display_protocol_host_tests
         COMMAND test_display_protocol
         WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")

add_test(NAME transport_bridge_host_tests
         COMMAND test_transport_bridge
         WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")

add_test(NAME ui_model_font_host_tests
         COMMAND test_ui_model
         WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
