#ifndef UI_FONT_ZH_16_H
#define UI_FONT_ZH_16_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#if defined(ESP_PLATFORM) || defined(LV_LVGL_H_INCLUDE_SIMPLE)
#include "lvgl.h"
#endif

#ifdef __cplusplus
extern "C" {
#endif

#if defined(ESP_PLATFORM) || defined(LV_LVGL_H_INCLUDE_SIMPLE)
LV_FONT_DECLARE(ui_font_zh_16);
#endif

/* Host-testable charset introspection (verifies 100% UI glyph coverage) */
bool ui_font_zh_16_contains_codepoint(uint32_t cp);
size_t ui_font_zh_16_glyph_count(void);

#ifdef __cplusplus
}
#endif

#endif /* UI_FONT_ZH_16_H */
