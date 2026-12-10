#include "ili9341_fsmc.h"
#include "board.h"
#include "font8x16.h"
#include "stm32f407xx.h"

#include <string.h>

/*
 * GK-407VET6 30-Pin FPC FSMC Mapping:
 *   FSMC_NE1 (CS1) = PD7  -> Bank1 Sector1 base 0x60000000
 *   FSMC_A16 (RS)  = PD11 -> 16-bit bus shifts A16 by 1 bit => 0x00020000
 *   FSMC_NOE (RD)  = PD4
 *   FSMC_NWE (WR)  = PD5
 *   FSMC_D0..D15   = PD14, PD15, PD0, PD1, PE7..PE15, PD8, PD9, PD10
 */
#define LCD_REG  (*((volatile uint16_t *)0x60000000UL))
#define LCD_RAM  (*((volatile uint16_t *)0x60020000UL))

static inline void lcd_write_cmd(uint16_t cmd) {
    LCD_REG = cmd;
}

static inline void lcd_write_data(uint16_t data) {
    LCD_RAM = data;
}

static void gpio_set_af12(GPIO_TypeDef *port, uint32_t pin_mask) {
    for (uint32_t pin = 0; pin < 16U; pin++) {
        if ((pin_mask & (1U << pin)) == 0U) {
            continue;
        }
        port->MODER = (port->MODER & ~(3U << (pin * 2U))) | (2U << (pin * 2U));
        port->OTYPER &= ~(1U << pin);
        port->OSPEEDR = (port->OSPEEDR & ~(3U << (pin * 2U))) | (3U << (pin * 2U));
        port->PUPDR &= ~(3U << (pin * 2U));
        if (pin < 8U) {
            port->AFR[0] = (port->AFR[0] & ~(0xFU << (pin * 4U))) | (12U << (pin * 4U));
        } else {
            port->AFR[1] = (port->AFR[1] & ~(0xFU << ((pin - 8U) * 4U))) | (12U << ((pin - 8U) * 4U));
        }
    }
}

static void fsmc_init(void) {
    RCC->AHB1ENR |= RCC_AHB1ENR_GPIODEN | RCC_AHB1ENR_GPIOEEN;
    RCC->AHB3ENR |= RCC_AHB3ENR_FSMCEN;

    /* PD0, PD1, PD4, PD5, PD7, PD8, PD9, PD10, PD11, PD14, PD15 */
    gpio_set_af12(GPIOD,
                  (1U << 0) | (1U << 1) | (1U << 4) | (1U << 5) | (1U << 7) |
                  (1U << 8) | (1U << 9) | (1U << 10) | (1U << 11) | (1U << 14) | (1U << 15));

    /* PE7..PE15 */
    gpio_set_af12(GPIOE,
                  (1U << 7) | (1U << 8) | (1U << 9) | (1U << 10) |
                  (1U << 11) | (1U << 12) | (1U << 13) | (1U << 14) | (1U << 15));

    /* Bank1 NE1 (BTCR[0] = BCR1, BTCR[1] = BTR1)
     * 16-bit SRAM, Mode A, write enabled, extended mode disabled
     */
    FSMC_Bank1->BTCR[0] = FSMC_BCR1_MBKEN | FSMC_BCR1_MWID_0 | FSMC_BCR1_WREN;

    /* HCLK = 168 MHz (5.95 ns/cycle): ADDSET=4 (~24 ns), DATAST=8 (~48 ns), BUSTURN=1 */
    FSMC_Bank1->BTCR[1] = (4U << 0)   /* ADDSET */
                        | (0U << 4)   /* ADDHLD */
                        | (8U << 8)   /* DATAST */
                        | (1U << 16); /* BUSTURN */
}

static void lcd_set_window(uint16_t x0, uint16_t y0, uint16_t x1, uint16_t y1) {
    lcd_write_cmd(0x2A);
    lcd_write_data(x0 >> 8);
    lcd_write_data(x0 & 0xFFU);
    lcd_write_data(x1 >> 8);
    lcd_write_data(x1 & 0xFFU);

    lcd_write_cmd(0x2B);
    lcd_write_data(y0 >> 8);
    lcd_write_data(y0 & 0xFFU);
    lcd_write_data(y1 >> 8);
    lcd_write_data(y1 & 0xFFU);

    lcd_write_cmd(0x2C);
}

void lcd_init(void) {
    fsmc_init();
    board_delay_ms(50);

    /* Software Reset */
    lcd_write_cmd(0x01);
    board_delay_ms(120);

    /* Power Control B */
    lcd_write_cmd(0xCF);
    lcd_write_data(0x00);
    lcd_write_data(0xC1);
    lcd_write_data(0x30);

    /* Power on sequence control */
    lcd_write_cmd(0xED);
    lcd_write_data(0x64);
    lcd_write_data(0x03);
    lcd_write_data(0x12);
    lcd_write_data(0x81);

    /* Driver timing control A */
    lcd_write_cmd(0xE8);
    lcd_write_data(0x85);
    lcd_write_data(0x10);
    lcd_write_data(0x7A);

    /* Power control A */
    lcd_write_cmd(0xCB);
    lcd_write_data(0x39);
    lcd_write_data(0x2C);
    lcd_write_data(0x00);
    lcd_write_data(0x34);
    lcd_write_data(0x02);

    /* Pump ratio control */
    lcd_write_cmd(0xF7);
    lcd_write_data(0x20);

    /* Driver timing control B */
    lcd_write_cmd(0xEA);
    lcd_write_data(0x00);
    lcd_write_data(0x00);

    /* Power Control 1 */
    lcd_write_cmd(0xC0);
    lcd_write_data(0x1B);

    /* Power Control 2 */
    lcd_write_cmd(0xC1);
    lcd_write_data(0x01);

    /* VCOM Control 1 & 2 */
    lcd_write_cmd(0xC5);
    lcd_write_data(0x30);
    lcd_write_data(0x30);
    lcd_write_cmd(0xC7);
    lcd_write_data(0xB7);

    /* Memory Access Control: Landscape 320x240, non-mirrored BGR (MX=1, MV=1, BGR=1 -> 0x68) */
    lcd_write_cmd(0x36);
    lcd_write_data(0x68);

    /* Pixel Format: 16-bit RGB565 */
    lcd_write_cmd(0x3A);
    lcd_write_data(0x55);

    /* Frame Rate Control (70 Hz) */
    lcd_write_cmd(0xB1);
    lcd_write_data(0x00);
    lcd_write_data(0x1B);

    /* Display Function Control */
    lcd_write_cmd(0xB6);
    lcd_write_data(0x0A);
    lcd_write_data(0xA2);

    /* Gamma */
    lcd_write_cmd(0xF2);
    lcd_write_data(0x00);
    lcd_write_cmd(0x26);
    lcd_write_data(0x01);

    /* Sleep Out & Display On */
    lcd_write_cmd(0x11);
    board_delay_ms(120);
    lcd_write_cmd(0x29);

    lcd_fill_screen(COL_BG);
    board_backlight_set(100);
}

void lcd_fill_rect(uint16_t x, uint16_t y, uint16_t w, uint16_t h, uint16_t color) {
    if (w == 0U || h == 0U || x >= LCD_WIDTH || y >= LCD_HEIGHT) {
        return;
    }
    if ((uint32_t)x + w > LCD_WIDTH) {
        w = (uint16_t)(LCD_WIDTH - x);
    }
    if ((uint32_t)y + h > LCD_HEIGHT) {
        h = (uint16_t)(LCD_HEIGHT - y);
    }
    lcd_set_window(x, y, (uint16_t)(x + w - 1U), (uint16_t)(y + h - 1U));
    uint32_t count = (uint32_t)w * (uint32_t)h;
    while (count--) {
        LCD_RAM = color;
    }
}

void lcd_fill_screen(uint16_t color) {
    lcd_fill_rect(0, 0, LCD_WIDTH, LCD_HEIGHT, color);
}

void lcd_draw_hline(uint16_t x, uint16_t y, uint16_t w, uint16_t color) {
    lcd_fill_rect(x, y, w, 1U, color);
}

void lcd_draw_vline(uint16_t x, uint16_t y, uint16_t h, uint16_t color) {
    lcd_fill_rect(x, y, 1U, h, color);
}

void lcd_draw_rect(uint16_t x, uint16_t y, uint16_t w, uint16_t h, uint16_t color) {
    if (w < 2U || h < 2U) {
        return;
    }
    lcd_draw_hline(x, y, w, color);
    lcd_draw_hline(x, (uint16_t)(y + h - 1U), w, color);
    lcd_draw_vline(x, y, h, color);
    lcd_draw_vline((uint16_t)(x + w - 1U), y, h, color);
}

void lcd_draw_pixel(uint16_t x, uint16_t y, uint16_t color) {
    if (x >= LCD_WIDTH || y >= LCD_HEIGHT) {
        return;
    }
    lcd_set_window(x, y, x, y);
    LCD_RAM = color;
}

void lcd_draw_line(int x0, int y0, int x1, int y1, uint16_t color) {
    int dx = (x1 > x0) ? (x1 - x0) : (x0 - x1);
    int sx = (x0 < x1) ? 1 : -1;
    int dy = -((y1 > y0) ? (y1 - y0) : (y0 - y1));
    int sy = (y0 < y1) ? 1 : -1;
    int err = dx + dy;

    for (;;) {
        if (x0 >= 0 && x0 < (int)LCD_WIDTH && y0 >= 0 && y0 < (int)LCD_HEIGHT) {
            lcd_draw_pixel((uint16_t)x0, (uint16_t)y0, color);
        }
        if (x0 == x1 && y0 == y1) {
            break;
        }
        int e2 = 2 * err;
        if (e2 >= dy) {
            err += dy;
            x0 += sx;
        }
        if (e2 <= dx) {
            err += dx;
            y0 += sy;
        }
    }
}

void lcd_draw_bar(uint16_t x, uint16_t y, uint16_t w, uint16_t h,
                  uint8_t pct, uint16_t fill_col, uint16_t track_col) {
    if (pct > 100U) {
        pct = 100U;
    }
    uint16_t fill_w = (uint16_t)(((uint32_t)w * pct) / 100U);
    if (fill_w > 0U) {
        lcd_fill_rect(x, y, fill_w, h, fill_col);
    }
    if (fill_w < w) {
        lcd_fill_rect((uint16_t)(x + fill_w), y, (uint16_t)(w - fill_w), h, track_col);
    }
}

static void lcd_draw_char(uint16_t x, uint16_t y, char c,
                          uint16_t fg, uint16_t bg, uint8_t scale) {
    uint8_t uc = (uint8_t)c;
    if (uc < 0x20U || uc > 0x7FU) {
        uc = '?';
    }
    const uint8_t *glyph = FONT6X8[uc - 0x20U];
    uint16_t cw = (uint16_t)(6U * scale);
    uint16_t ch = (uint16_t)(8U * scale);
    if (x + cw > LCD_WIDTH || y + ch > LCD_HEIGHT) {
        return;
    }

    lcd_set_window(x, y, (uint16_t)(x + cw - 1U), (uint16_t)(y + ch - 1U));
    for (uint8_t row = 0; row < 8U; row++) {
        for (uint8_t sy = 0; sy < scale; sy++) {
            for (uint8_t col = 0; col < 6U; col++) {
                uint16_t px = (glyph[col] & (1U << row)) ? fg : bg;
                for (uint8_t sx = 0; sx < scale; sx++) {
                    LCD_RAM = px;
                }
            }
        }
    }
}

void lcd_draw_string(uint16_t x, uint16_t y, const char *str,
                     uint16_t fg, uint16_t bg, uint8_t scale) {
    uint16_t step = (uint16_t)(6U * scale);
    while (*str != '\0') {
        lcd_draw_char(x, y, *str++, fg, bg, scale);
        x = (uint16_t)(x + step);
    }
}

void lcd_draw_string_right(uint16_t right_x, uint16_t y, const char *str,
                           uint16_t fg, uint16_t bg, uint8_t scale) {
    uint16_t len = (uint16_t)strlen(str);
    uint16_t total_w = (uint16_t)(len * 6U * scale);
    uint16_t x = (right_x > total_w) ? (uint16_t)(right_x - total_w) : 0U;
    lcd_draw_string(x, y, str, fg, bg, scale);
}

void lcd_draw_string_center(uint16_t center_x, uint16_t y, const char *str,
                            uint16_t fg, uint16_t bg, uint8_t scale) {
    uint16_t len = (uint16_t)strlen(str);
    uint16_t total_w = (uint16_t)(len * 6U * scale);
    uint16_t x = (center_x > total_w / 2U) ? (uint16_t)(center_x - total_w / 2U) : 0U;
    lcd_draw_string(x, y, str, fg, bg, scale);
}
