if(ESP_PLATFORM)
    idf_component_register(
        SRCS
            "src/display_transport.c"
            "src/display_transport_uart.c"
            "src/display_transport_loopback.c"
            "src/display_bridge.c"
        INCLUDE_DIRS "include"
        REQUIRES display_protocol driver freertos
    )
else()
    add_library(display_transport STATIC
        src/display_transport.c
        src/display_transport_loopback.c
        src/display_bridge.c
    )
    target_include_directories(display_transport PUBLIC
        "${CMAKE_CURRENT_SOURCE_DIR}/include"
    )
    target_link_libraries(display_transport PUBLIC display_protocol)
    target_compile_features(display_transport PUBLIC c_std_99)
    if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(display_transport PRIVATE -Wall -Wextra -Werror)
    endif()
endif()
