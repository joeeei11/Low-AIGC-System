#include "ui_dashboard.h"
#include "ili9341_fsmc.h"

#include <stdio.h>

/* Last rendered screen mode to avoid full-screen flicker */
typedef enum {
    SCREEN_NONE = 0,
    SCREEN_OFFLINE,
    SCREEN_ONLINE_NORMAL,
    SCREEN_ONLINE_ALERT,
    SCREEN_WIPE_HOLD,
} screen_mode_t;

static screen_mode_t s_last_mode = SCREEN_NONE;

static uint16_t temp_color(int16_t c10) {
    if (c10 >= 750) return COL_RED;
    if (c10 >= 600) return COL_AMBER;
    return COL_GREEN;
}

static void fmt_temp(char *buf, size_t len, int16_t c10) {
    int whole = c10 / 10;
    int frac = c10 % 10;
    if (frac < 0) frac = -frac;
    snprintf(buf, len, "%d.%d\x7F" "C", whole, frac);
}

static void draw_offline_screen(uint8_t backlight_pct) {
    char buf[40];

    lcd_fill_screen(COL_BG);

    /* Topbar (0..26) */
    lcd_fill_rect(0, 0, 320, 26, COL_TOPBAR);
    lcd_draw_hline(0, 26, 320, COL_BORDER);
    lcd_fill_rect(8, 9, 8, 8, COL_RED);
    lcd_draw_string(22, 9, "RK3576 MONITOR", COL_TEXT_SEC, COL_TOPBAR, 1);
    lcd_draw_string_right(312, 9, "USB OFFLINE", COL_RED, COL_TOPBAR, 1);

    /* Center Offline Card (6, 34, 308, 176) */
    lcd_fill_rect(6, 34, 308, 176, COL_CARD);
    lcd_draw_rect(6, 34, 308, 176, COL_BORDER);

    lcd_draw_string_center(160, 78, "--.-\x7F" "C", COL_TEXT_MUTED, COL_CARD, 4);
    lcd_draw_string_center(160, 130, "Waiting for RK3576 USB CDC (/dev/ttySTM32)", COL_TEXT_SEC, COL_CARD, 1);
    lcd_draw_string_center(160, 152, "STM32F407VET6  ILI9341 320x240 FSMC  USB-FS", COL_TEXT_MUTED, COL_CARD, 1);

    /* Footer (218..240) */
    lcd_fill_rect(0, 218, 320, 22, COL_PLOT_BG);
    lcd_draw_hline(0, 218, 320, COL_DIVIDER);
    lcd_draw_string(8, 225, "Plug Type-C -> RK3576 USB-HOST", COL_TEXT_MUTED, COL_PLOT_BG, 1);
    snprintf(buf, sizeof(buf), "K0:BL %3u%%", (unsigned)backlight_pct);
    lcd_draw_string_right(312, 225, buf, COL_TEXT_MUTED, COL_PLOT_BG, 1);
}

static void draw_online_static_chrome(bool is_alert) {
    uint16_t thermal_bg = is_alert ? COL_RED_BG : COL_CARD;
    uint16_t thermal_bd = is_alert ? COL_RED : COL_BORDER;

    lcd_fill_screen(COL_BG);

    /* Topbar */
    lcd_fill_rect(0, 0, 320, 26, COL_TOPBAR);
    lcd_draw_hline(0, 26, 320, COL_BORDER);
    lcd_fill_rect(8, 9, 8, 8, is_alert ? COL_RED : COL_GREEN);
    lcd_draw_string(22, 9, "RK3576 MONITOR", COL_TEXT_PRI, COL_TOPBAR, 1);

    /* Left Card: Thermal Core (6, 32, 150, 106) */
    lcd_fill_rect(6, 32, 150, 106, thermal_bg);
    lcd_draw_rect(6, 32, 150, 106, thermal_bd);
    if (is_alert) {
        lcd_draw_rect(7, 33, 148, 104, COL_RED);
    }
    lcd_draw_string(14, 39, "SOC TEMP", is_alert ? COL_RED : COL_TEXT_SEC, thermal_bg, 1);
    lcd_draw_hline(14, 96, 134, is_alert ? COL_RED_GRID : COL_DIVIDER);
    lcd_draw_string(14, 102, "NPU TEMP", COL_TEXT_SEC, thermal_bg, 1);
    lcd_draw_string(88, 102, "A72 TEMP", COL_TEXT_SEC, thermal_bg, 1);

    /* Right Card: Compute & Memory (162, 32, 152, 106) */
    lcd_fill_rect(162, 32, 152, 106, COL_CARD);
    lcd_draw_rect(162, 32, 152, 106, COL_BORDER);
    lcd_draw_string(170, 39, "NPU FREQ", COL_TEXT_SEC, COL_CARD, 1);
    lcd_draw_string(170, 80, "RAM", COL_TEXT_SEC, COL_CARD, 1);
    lcd_draw_string(170, 108, "CPU LOAD", COL_TEXT_SEC, COL_CARD, 1);

    /* Bottom Card: 60s Trend (6, 144, 308, 70) */
    lcd_fill_rect(6, 144, 308, 70, COL_CARD);
    lcd_draw_rect(6, 144, 308, 70, is_alert ? COL_RED : COL_BORDER);
    lcd_draw_string(14, 150, is_alert ? "60s TREND - HOT ALERT (LED2)" : "60s THERMAL TREND",
                    is_alert ? COL_RED : COL_TEXT_SEC, COL_CARD, 1);
    if (!is_alert) {
        lcd_draw_string_right(306, 150, "SoC(G) NPU(C) 30-80C", COL_TEXT_MUTED, COL_CARD, 1);
    }

    /* Footer */
    lcd_fill_rect(0, 218, 320, 22, COL_PLOT_BG);
    lcd_draw_hline(0, 218, 320, COL_DIVIDER);
}

static void draw_trend_chart(const telemetry_state_t *st) {
    /* Plot region: x=14..306 (w=292), y=164..208 (h=44) */
    const uint16_t px = 14;
    const uint16_t py = 164;
    const uint16_t pw = 292;
    const uint16_t ph = 44;

    lcd_fill_rect(px, py, pw, ph, COL_PLOT_BG);

    /* Gridlines: 60C -> y = py + ph - (60-30)/(80-30)*ph = py + 17; 75C -> py + 4 */
    lcd_draw_hline(px, (uint16_t)(py + 17), pw, COL_DIVIDER);
    lcd_draw_hline(px, (uint16_t)(py + 4), pw, COL_RED_GRID);

    if (st->hist_count < 2U) {
        return;
    }

    /* Draw oldest -> newest across width */
    uint8_t count = st->hist_count;
    uint8_t start = (uint8_t)((st->hist_head + TELEM_HISTORY_LEN - count) % TELEM_HISTORY_LEN);

    int prev_x = -1, prev_soc_y = -1, prev_npu_y = -1;
    for (uint8_t i = 0; i < count; i++) {
        uint8_t idx = (uint8_t)((start + i) % TELEM_HISTORY_LEN);
        int x = (int)px + (int)((uint32_t)i * (pw - 2U) / (TELEM_HISTORY_LEN - 1U));

        int soc_c10 = st->hist_soc[idx];
        int npu_c10 = st->hist_npu[idx];
        if (soc_c10 < 300) soc_c10 = 300;
        if (soc_c10 > 800) soc_c10 = 800;
        if (npu_c10 < 300) npu_c10 = 300;
        if (npu_c10 > 800) npu_c10 = 800;

        int soc_y = (int)(py + ph - 2U) - ((soc_c10 - 300) * (int)(ph - 4U)) / 500;
        int npu_y = (int)(py + ph - 2U) - ((npu_c10 - 300) * (int)(ph - 4U)) / 500;

        if (prev_x >= 0) {
            uint16_t soc_col = temp_color((int16_t)soc_c10);
            lcd_draw_line(prev_x, prev_npu_y, x, npu_y, COL_CYAN);
            lcd_draw_line(prev_x, prev_soc_y, x, soc_y, soc_col);
            lcd_draw_line(prev_x, prev_soc_y + 1, x, soc_y + 1, soc_col);
        }
        prev_x = x;
        prev_soc_y = soc_y;
        prev_npu_y = npu_y;
    }
}

void ui_dashboard_init(void) {
    s_last_mode = SCREEN_NONE;
}

static void draw_wipe_hold_screen(uint8_t wipe_hold_pct, bool full_redraw) {
    if (full_redraw) {
        lcd_fill_screen(COL_BG);
        lcd_fill_rect(18, 28, 284, 184, COL_CARD);
        lcd_draw_rect(18, 28, 284, 184, COL_RED);
        lcd_draw_rect(19, 29, 282, 182, COL_RED);
        lcd_draw_string_center(160, 52, "PRIVACY WIPE", COL_RED, COL_CARD, 1);
        lcd_draw_string_center(160, 80, "CLEAR HISTORY", COL_TEXT_PRI, COL_CARD, 2);
        lcd_draw_string_center(160, 152, "Hold K0 2s to wipe local texts", COL_TEXT_SEC, COL_CARD, 1);
        lcd_draw_string_center(160, 174, "DELETE /api/history/texts", COL_TEXT_MUTED, COL_CARD, 1);
    }
    lcd_draw_bar(48, 122, 224, 12, wipe_hold_pct, COL_RED, COL_DIVIDER);
}

void ui_dashboard_render(const telemetry_state_t *st,
                         uint8_t backlight_pct,
                         uint8_t wipe_hold_pct,
                         uint32_t now_ms,
                         bool force_full) {
    char buf[40];

    if (wipe_hold_pct > 0U && st->online) {
        bool full = force_full || (s_last_mode != SCREEN_WIPE_HOLD);
        draw_wipe_hold_screen(wipe_hold_pct, full);
        s_last_mode = SCREEN_WIPE_HOLD;
        return;
    }

    if (!st->online) {
        if (force_full || s_last_mode != SCREEN_OFFLINE) {
            draw_offline_screen(backlight_pct);
            s_last_mode = SCREEN_OFFLINE;
        } else {
            snprintf(buf, sizeof(buf), "K0:BL %3u%%", (unsigned)backlight_pct);
            lcd_draw_string_right(312, 225, buf, COL_TEXT_MUTED, COL_PLOT_BG, 1);
        }
        return;
    }

    int16_t disp_soc = st->smooth_inited ? (int16_t)(st->smooth_soc_c10 + 0.5f) : st->soc_c10;
    uint8_t disp_cpu = st->smooth_inited ? (uint8_t)(st->smooth_cpu_pct + 0.5f) : st->cpu_pct;
    if (disp_cpu > 100U) disp_cpu = 100U;
    uint8_t disp_ram = st->smooth_inited ? (uint8_t)(st->smooth_ram_pct + 0.5f) : 0U;
    if (disp_ram > 100U) disp_ram = 100U;

    bool is_alert = (st->soc_c10 >= 750);
    screen_mode_t target_mode = is_alert ? SCREEN_ONLINE_ALERT : SCREEN_ONLINE_NORMAL;

    if (force_full || s_last_mode != target_mode) {
        draw_online_static_chrome(is_alert);
        s_last_mode = target_mode;
    }

    uint16_t thermal_bg = is_alert ? COL_RED_BG : COL_CARD;
    uint16_t soc_col = temp_color(disp_soc);

    /* Topbar: RKLLM & API pills + Power Profile pill */
    uint16_t rkllm_bg = st->rkllm_ok ? COL_GREEN_BG : COL_RED_BG;
    uint16_t rkllm_fg = st->rkllm_ok ? COL_GREEN : COL_RED;
    lcd_fill_rect(126, 5, 42, 16, rkllm_bg);
    lcd_draw_rect(126, 5, 42, 16, rkllm_fg);
    lcd_draw_string(132, 9, "RKLLM", rkllm_fg, rkllm_bg, 1);

    uint16_t api_bg = st->srv_ok ? COL_GREEN_BG : COL_RED_BG;
    uint16_t api_fg = st->srv_ok ? COL_GREEN : COL_RED;
    lcd_fill_rect(172, 5, 30, 16, api_bg);
    lcd_draw_rect(172, 5, 30, 16, api_fg);
    lcd_draw_string(178, 9, "API", api_fg, api_bg, 1);

    const char *pwr_tag = (st->power_profile == PWR_ECO) ? "ECO 500M" :
                          (st->power_profile == PWR_PERFORMANCE) ? "PRF 950M" : "BAL 800M";
    uint16_t pwr_fg = (st->power_profile == PWR_ECO) ? COL_GREEN :
                      (st->power_profile == PWR_PERFORMANCE) ? COL_AMBER : COL_CYAN;
    uint16_t pwr_bg = (st->power_profile == PWR_ECO) ? COL_GREEN_BG : COL_CYAN_BG;
    lcd_fill_rect(208, 5, 104, 16, pwr_bg);
    lcd_draw_rect(208, 5, 104, 16, pwr_fg);
    lcd_draw_string_center(260, 9, pwr_tag, pwr_fg, pwr_bg, 1);

    /* Thermal Core: MAX + FPU-smoothed Hero SoC + NPU & A72 */
    char tbuf[12];
    fmt_temp(tbuf, sizeof(tbuf), st->max_soc_c10);
    snprintf(buf, sizeof(buf), "MAX %s", tbuf);
    lcd_fill_rect(72, 39, 78, 10, thermal_bg);
    lcd_draw_string_right(148, 39, buf, is_alert ? COL_RED : COL_TEXT_MUTED, thermal_bg, 1);

    fmt_temp(tbuf, sizeof(tbuf), disp_soc);
    lcd_fill_rect(12, 54, 138, 34, thermal_bg);
    lcd_draw_string(14, 56, tbuf, soc_col, thermal_bg, 3);

    fmt_temp(tbuf, sizeof(tbuf), st->npu_c10);
    lcd_fill_rect(12, 114, 72, 18, thermal_bg);
    lcd_draw_string(14, 115, tbuf, COL_CYAN, thermal_bg, 2);

    fmt_temp(tbuf, sizeof(tbuf), st->a72_c10);
    lcd_fill_rect(86, 114, 64, 18, thermal_bg);
    lcd_draw_string(88, 115, tbuf, COL_TEXT_PRI, thermal_bg, 2);

    /* Compute Card: NPU Badge & Freq */
    uint16_t npu_col = (st->npu_mhz > 0 && st->npu_mhz < 900) ? COL_AMBER : COL_CYAN;
    uint16_t badge_bg = st->npu_busy ? COL_CYAN_BG : COL_PLOT_BG;
    uint16_t badge_fg = st->npu_busy ? COL_CYAN : COL_TEXT_MUTED;
    lcd_fill_rect(268, 37, 38, 14, badge_bg);
    lcd_draw_rect(268, 37, 38, 14, badge_fg);
    lcd_draw_string(274, 40, st->npu_busy ? "BUSY" : "IDLE", badge_fg, badge_bg, 1);

    snprintf(buf, sizeof(buf), "%u MHz  ", (unsigned)st->npu_mhz);
    lcd_fill_rect(170, 54, 136, 18, COL_CARD);
    lcd_draw_string(170, 55, buf, npu_col, COL_CARD, 2);

    /* RAM value & FPU-smoothed bar */
    snprintf(buf, sizeof(buf), "%u.%u/%u.%uG",
             (unsigned)(st->ram_used_mb / 1000U), (unsigned)((st->ram_used_mb % 1000U) / 100U),
             (unsigned)(st->ram_tot_mb / 1000U), (unsigned)((st->ram_tot_mb % 1000U) / 100U));
    lcd_fill_rect(210, 80, 96, 10, COL_CARD);
    lcd_draw_string_right(306, 80, buf, COL_TEXT_PRI, COL_CARD, 1);
    lcd_draw_bar(170, 93, 136, 8, disp_ram,
                 (disp_ram >= 80U) ? COL_AMBER : COL_PURPLE, COL_DIVIDER);

    /* CPU value & FPU-smoothed bar */
    snprintf(buf, sizeof(buf), "%3u%%", (unsigned)disp_cpu);
    lcd_fill_rect(256, 108, 50, 10, COL_CARD);
    lcd_draw_string_right(306, 108, buf, COL_TEXT_PRI, COL_CARD, 1);
    lcd_draw_bar(170, 121, 136, 8, disp_cpu,
                 (disp_cpu >= 85U) ? COL_RED : COL_GREEN, COL_DIVIDER);

    /* 60s Thermal Trend Chart */
    draw_trend_chart(st);

    /* Footer: Wipe confirmation banner OR IP + K0 hint */
    lcd_fill_rect(0, 219, 320, 21, COL_PLOT_BG);
    if (st->wipe_banner_until_ms != 0U && (int32_t)(st->wipe_banner_until_ms - now_ms) > 0) {
        if (st->wipe_ack_ok) {
            snprintf(buf, sizeof(buf), "WIPED %u JOBS - LOCAL ZERO RESIDUE",
                     (unsigned)st->wipe_cleared_jobs);
            lcd_draw_string_center(160, 225, buf, COL_GREEN, COL_PLOT_BG, 1);
        } else {
            lcd_draw_string_center(160, 225, "WIPE FAILED - CHECK API", COL_RED, COL_PLOT_BG, 1);
        }
    } else {
        snprintf(buf, sizeof(buf), "IP %s", st->ip);
        lcd_draw_string(8, 225, buf, COL_TEXT_SEC, COL_PLOT_BG, 1);
        lcd_draw_string_right(312, 225, "K0:PWR / 2s:WIPE", COL_TEXT_MUTED, COL_PLOT_BG, 1);
    }
}
