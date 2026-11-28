idf_component_register(
    SRCS
        "app_main.c"
        "szpi_board.c"
    INCLUDE_DIRS "."
    REQUIRES
        display_protocol
        transport
        ui
        driver
        esp_lcd
        esp_timer
        freertos
        lvgl
)
