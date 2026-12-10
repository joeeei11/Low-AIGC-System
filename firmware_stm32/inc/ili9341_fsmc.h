#ifndef ILI9341_FSMC_H_
#define ILI9341_FSMC_H_

#include <stdint.h>

#define LCD_WIDTH   320U
#define LCD_HEIGHT  240U

/* RGB565 helper macro */
#define RGB565(r, g, b) ((uint16_t)((((r) & 0xF8U) << 8) | (((g) & 0xFCU) << 3) | ((b) >> 3)))

/* Obsidian Precision dark palette (matching Figma & ESP32-C3) */
#define COL_BG          RGB565(11, 15, 23)     /* #0B0F17 */
#define COL_TOPBAR      RGB565(17, 24, 39)     /* #111827 */
#define COL_CARD        RGB565(19, 26, 38)     /* #131A26 */
#define COL_PLOT_BG     RGB565(14, 20, 32)     /* #0E1420 */
#define COL_BORDER      RGB565(36, 48, 68)     /* #243044 */
#define COL_DIVIDER     RGB565(30, 41, 59)     /* #1E293B */
#define COL_TEXT_PRI    RGB565(241, 245, 249)  /* #F1F5F9 */
#define COL_TEXT_SEC    RGB565(138, 153, 176)  /* #8A99B0 */
#define COL_TEXT_MUTED  RGB565(88, 102, 126)   /* #58667E */
#define COL_GREEN       RGB565(34, 197, 94)    /* #22C55E */
#define COL_GREEN_BG    RGB565(20, 70, 36)     /* pill bg */
#define COL_CYAN        RGB565(56, 189, 248)   /* #38BDF8 */
#define COL_CYAN_BG     RGB565(12, 74, 110)    /* pill bg */
#define COL_AMBER       RGB565(245, 158, 11)   /* #F59E0B */
#define COL_RED         RGB565(239, 68, 68)    /* #EF4444 */
#define COL_RED_BG      RGB565(46, 20, 30)     /* alert card bg */
#define COL_RED_GRID    RGB565(72, 31, 38)     /* 75C gridline */
#define COL_PURPLE      RGB565(167, 139, 250)  /* #A78BFA */

void lcd_init(void);
void lcd_fill_screen(uint16_t color);
void lcd_fill_rect(uint16_t x, uint16_t y, uint16_t w, uint16_t h, uint16_t color);
void lcd_draw_rect(uint16_t x, uint16_t y, uint16_t w, uint16_t h, uint16_t color);
void lcd_draw_hline(uint16_t x, uint16_t y, uint16_t w, uint16_t color);
void lcd_draw_vline(uint16_t x, uint16_t y, uint16_t h, uint16_t color);
void lcd_draw_pixel(uint16_t x, uint16_t y, uint16_t color);
void lcd_draw_line(int x0, int y0, int x1, int y1, uint16_t color);
void lcd_draw_bar(uint16_t x, uint16_t y, uint16_t w, uint16_t h,
                  uint8_t pct, uint16_t fill_col, uint16_t track_col);

/* Draw scaled ASCII string (scale 1 = 6x8, scale 2 = 12x16, scale 3 = 18x24, scale 4 = 24x32)
 * Use '\x7F' for the degree symbol '°'. */
void lcd_draw_string(uint16_t x, uint16_t y, const char *str,
                     uint16_t fg, uint16_t bg, uint8_t scale);
void lcd_draw_string_right(uint16_t right_x, uint16_t y, const char *str,
                           uint16_t fg, uint16_t bg, uint8_t scale);
void lcd_draw_string_center(uint16_t center_x, uint16_t y, const char *str,
                            uint16_t fg, uint16_t bg, uint8_t scale);

#endif /* ILI9341_FSMC_H_ */
