if(ESP_PLATFORM)
    idf_component_register(
        SRCS "src/display_protocol.c"
        INCLUDE_DIRS "include"
    )
else()
    add_library(display_protocol STATIC
        src/display_protocol.c
    )
    target_include_directories(display_protocol PUBLIC
        "${CMAKE_CURRENT_SOURCE_DIR}/include"
    )
    target_compile_features(display_protocol PUBLIC c_std_99)
    if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(display_protocol PRIVATE -Wall -Wextra -Werror)
    endif()
endif()
