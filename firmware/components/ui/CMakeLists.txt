if(ESP_PLATFORM)
    idf_component_register(
        SRCS
            "src/display_ui_model.c"
            "src/ui_font_zh_16.c"
            "src/display_ui.c"
        INCLUDE_DIRS "include"
        REQUIRES display_protocol lvgl
    )
else()
    add_library(display_ui_host STATIC
        src/display_ui_model.c
        src/ui_font_zh_16.c
    )
    target_include_directories(display_ui_host PUBLIC
        "${CMAKE_CURRENT_SOURCE_DIR}/include"
    )
    target_link_libraries(display_ui_host PUBLIC display_protocol)
    target_compile_features(display_ui_host PUBLIC c_std_99)
    if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(display_ui_host PRIVATE -Wall -Wextra -Werror)
    endif()
endif()
