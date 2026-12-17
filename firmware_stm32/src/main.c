#include "board.h"
#include "ili9341_fsmc.h"
#include "telemetry.h"
#include "tusb.h"
#include "ui_dashboard.h"

#include <stdio.h>
#include <string.h>

#define LINE_BUF_MAX 256U

typedef struct {
    char     buf[LINE_BUF_MAX];
    uint16_t len;
} line_acc_t;

static line_acc_t s_usb_line;
static line_acc_t s_uart_line;
static telemetry_state_t s_telem;

static void send_cdc_line(const char *line) {
    if (!tud_cdc_connected()) {
        return;
    }
    tud_cdc_write_str(line);
    tud_cdc_write_flush();
}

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
    ui_dashboard_render(&s_telem, board_backlight_get(), 0U, 0U, true);

    uint32_t last_led_ms = 0U;
    uint32_t last_anim_ms = 0U;
    bool key_prev = false;
    uint32_t key_down_ms = 0U;
    bool key_long_fired = false;
    uint8_t prev_wipe_hold_pct = 0U;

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

        /* 5. Handle KEY K0 (PA0):
         *    - Online short press (35..350ms): cycle RK3576 power profile (ECO/BAL/PRF)
         *    - Online long press (2000ms): hold-to-confirm physical privacy wipe
         *    - Offline short press: cycle backlight 100->50->20%
         */
        bool key_now = board_key_pressed();
        uint8_t wipe_hold_pct = 0U;

        if (key_now && !key_prev) {
            key_down_ms = now;
            key_long_fired = false;
        } else if (key_now && !key_long_fired) {
            uint32_t held = (uint32_t)(now - key_down_ms);
            if (s_telem.online && held >= 350U) {
                if (held >= 2000U) {
                    send_cdc_line("{\"cmd\":\"wipe_history\"}\n");
                    key_long_fired = true;
                    wipe_hold_pct = 0U;
                    dirty = true;
                } else {
                    uint32_t pct = ((held - 350U) * 100U) / 1650U;
                    if (pct < 1U) pct = 1U;
                    if (pct > 100U) pct = 100U;
                    wipe_hold_pct = (uint8_t)pct;
                }
            } else if (!s_telem.online && held >= 1000U) {
                telemetry_reset_max(&s_telem);
                key_long_fired = true;
                dirty = true;
            }
        } else if (!key_now && key_prev && !key_long_fired) {
            uint32_t held = (uint32_t)(now - key_down_ms);
            if (held >= 35U && held < 350U) {
                if (s_telem.online) {
                    power_profile_t nxt = (power_profile_t)(((int)s_telem.power_profile + 1) % 3);
                    s_telem.power_profile = nxt;
                    char cmd[64];
                    snprintf(cmd, sizeof(cmd), "{\"cmd\":\"set_power\",\"profile\":\"%s\"}\n",
                             telemetry_power_name(nxt));
                    send_cdc_line(cmd);
                    dirty = true;
                } else {
                    uint8_t cur = board_backlight_get();
                    uint8_t nxt = (cur >= 90U) ? 50U : (cur >= 40U) ? 20U : 100U;
                    board_backlight_set(nxt);
                    dirty = true;
                }
            } else if (prev_wipe_hold_pct > 0U) {
                /* Released before 2s -> cancel wipe and restore dashboard */
                dirty = true;
            }
        }
        key_prev = key_now;

        if (wipe_hold_pct != prev_wipe_hold_pct) {
            prev_wipe_hold_pct = wipe_hold_pct;
            dirty = true;
        }

        /* 6. 30 Hz FPU smooth interpolation tick */
        if ((uint32_t)(now - last_anim_ms) >= 33U) {
            last_anim_ms = now;
            if (wipe_hold_pct == 0U && telemetry_step_smooth(&s_telem)) {
                dirty = true;
            }
        }

        /* 7. Render dashboard on change */
        if (dirty) {
            ui_dashboard_render(&s_telem, board_backlight_get(), wipe_hold_pct, now, false);
        }

        /* 8. LED2 (PA8): fast blink (150ms) on thermal alert >=75C, calm heartbeat (1000ms) online */
        uint32_t led_period = (!s_telem.online) ? 2000U :
                              (s_telem.soc_c10 >= 750) ? 150U : 1000U;
        if ((uint32_t)(now - last_led_ms) >= led_period) {
            last_led_ms = now;
            board_led_toggle();
        }
    }
}
