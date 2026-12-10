#include "board.h"
#include "ili9341_fsmc.h"
#include "telemetry.h"
#include "tusb.h"
#include "ui_dashboard.h"

#include <string.h>

#define LINE_BUF_MAX 256U

typedef struct {
    char     buf[LINE_BUF_MAX];
    uint16_t len;
} line_acc_t;

static line_acc_t s_usb_line;
static line_acc_t s_uart_line;
static telemetry_state_t s_telem;

static void feed_byte(line_acc_t *acc, uint8_t ch, uint32_t now_ms, bool *dirty) {
    if (ch == '\r') {
        return;
    }
    if (ch == '\n') {
        if (acc->len > 0U) {
            acc->buf[acc->len] = '\0';
            if (telemetry_feed_line(&s_telem, acc->buf, now_ms)) {
                *dirty = true;
            }
            acc->len = 0U;
        }
        return;
    }
    if (acc->len + 1U < LINE_BUF_MAX) {
        acc->buf[acc->len++] = (char)ch;
    } else {
        acc->len = 0U; /* drop oversized garbage line */
    }
}

int main(void) {
    board_init();
    lcd_init();
    telemetry_init(&s_telem);
    ui_dashboard_init();

    /* Start TinyUSB Device on OTG_FS (PA11/PA12) */
    tusb_init();

    /* Draw initial Offline Waiting screen */
    ui_dashboard_render(&s_telem, board_backlight_get(), true);

    uint32_t last_led_ms = 0U;
    bool key_prev = false;
    uint32_t key_down_ms = 0U;
    bool key_long_fired = false;

    for (;;) {
        uint32_t now = board_millis();
        bool dirty = false;

        /* 1. Service TinyUSB device stack */
        tud_task();

        /* 2. Drain USB CDC RX */
        while (tud_cdc_available()) {
            uint8_t chunk[64];
            uint32_t n = tud_cdc_read(chunk, sizeof(chunk));
            for (uint32_t i = 0; i < n; i++) {
                feed_byte(&s_usb_line, chunk[i], now, &dirty);
            }
        }

        /* 3. Drain secondary USART1 RX (PA9/PA10) */
        uint8_t ub = 0U;
        while (board_uart1_read_byte(&ub)) {
            feed_byte(&s_uart_line, ub, now, &dirty);
        }

        /* 4. Check 5-second offline watchdog */
        if (telemetry_tick_offline(&s_telem, now)) {
            dirty = true;
        }

        /* 5. Handle KEY K0 (PA0): short press cycles backlight 100->50->20%, long press resets MAX */
        bool key_now = board_key_pressed();
        if (key_now && !key_prev) {
            key_down_ms = now;
            key_long_fired = false;
        } else if (key_now && !key_long_fired && (uint32_t)(now - key_down_ms) >= 1000U) {
            telemetry_reset_max(&s_telem);
            key_long_fired = true;
            dirty = true;
        } else if (!key_now && key_prev && !key_long_fired && (uint32_t)(now - key_down_ms) >= 35U) {
            uint8_t cur = board_backlight_get();
            uint8_t nxt = (cur >= 90U) ? 50U : (cur >= 40U) ? 20U : 100U;
            board_backlight_set(nxt);
            dirty = true;
        }
        key_prev = key_now;

        /* 6. Render dashboard on change */
        if (dirty) {
            ui_dashboard_render(&s_telem, board_backlight_get(), false);
        }

        /* 7. LED2 (PA8): fast blink (150ms) on thermal alert >=75C, calm heartbeat (1000ms) online */
        uint32_t led_period = (!s_telem.online) ? 2000U :
                              (s_telem.soc_c10 >= 750) ? 150U : 1000U;
        if ((uint32_t)(now - last_led_ms) >= led_period) {
            last_led_ms = now;
            board_led_toggle();
        }
    }
}
