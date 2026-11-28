#ifndef SZPI_BOARD_H
#define SZPI_BOARD_H

#include <stdbool.h>
#include <stdint.h>

#ifdef ESP_PLATFORM
#include "esp_err.h"
#include "lvgl.h"
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define SZPI_LCD_H_RES  240u
#define SZPI_LCD_V_RES  320u

#ifdef ESP_PLATFORM

/*
 * Initializes LCSC SZPI ESP32-C3 display & touch peripherals:
 *   - I2C0 master (PCA9557 IO expander + FT6336 capacitive touch)
 *   - ST7789 240x320 SPI LCD + LEDC PWM backlight
 *   - LVGL v8.3 with single partial RGB565 draw buffer (10 lines = 4.8 KB)
 *   - 2 ms periodic esp_timer driving lv_tick_inc()
 */
esp_err_t szpi_board_init(void);

/* Sets LCD backlight brightness percentage (0..100) via LEDC PWM */
esp_err_t szpi_board_set_backlight(uint8_t brightness_pct);

/* Polls FT6336 capacitive touch controller over I2C0 */
bool szpi_board_touch_read(uint16_t *out_x, uint16_t *out_y);

#endif /* ESP_PLATFORM */

#ifdef __cplusplus
}
#endif

#endif /* SZPI_BOARD_H */
