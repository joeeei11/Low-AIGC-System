#include "display_ui.h"

#if defined(ESP_PLATFORM) || defined(LV_LVGL_H_INCLUDE_SIMPLE)

#include "ui_font_zh_16.h"

#include <stdio.h>
#include <string.h>

/*
 * Figma AIGCwriter Tokens — Obsidian Precision (240x320 IPS Portrait)
 * Solid-surface layering + 1px borders + zero shadow blur for high-FPS LVGL rendering.
 */
#define UI_COLOR_BG           lv_color_hex(0x090B10) /* bg/canvas */
#define UI_COLOR_SURFACE      lv_color_hex(0x11151E) /* bg/surface */
#define UI_COLOR_ELEVATED     lv_color_hex(0x181E2B) /* bg/elevated */
#define UI_COLOR_NAV_BG       lv_color_hex(0x0C1017) /* bg/nav */
#define UI_COLOR_BORDER       lv_color_hex(0x232B3B) /* border/subtle */
#define UI_COLOR_TEXT         lv_color_hex(0xF3F6FC) /* text/primary */
#define UI_COLOR_MUTED        lv_color_hex(0x8E9BB0) /* text/secondary */
#define UI_COLOR_DIM          lv_color_hex(0x5B677D) /* text/muted */
#define UI_COLOR_ACCENT       lv_color_hex(0x38BDF8) /* accent/primary */
#define UI_COLOR_ACCENT_SOFT  lv_color_hex(0x122B3B) /* accent/primary-soft */
#define UI_COLOR_GREEN        lv_color_hex(0x22C55E) /* status/success */
#define UI_COLOR_GREEN_SOFT   lv_color_hex(0x0F291E) /* status/success-soft */
#define UI_COLOR_AMBER        lv_color_hex(0xF59E0B) /* status/warning */
#define UI_COLOR_AMBER_SOFT   lv_color_hex(0x2D210B) /* status/warning-soft */
#define UI_COLOR_RED          lv_color_hex(0xF43F5E) /* status/danger */
#define UI_COLOR_RED_SOFT     lv_color_hex(0x2E121B) /* status/danger-soft */
#define UI_COLOR_OFFLINE      lv_color_hex(0x475569) /* status/offline */

#define UI_SCREEN_W           240
#define UI_SCREEN_H           320
#define UI_TOPBAR_H           34
#define UI_NAV_H              44
#define UI_BODY_H             (UI_SCREEN_H - UI_NAV_H)

static void update_nav_highlight(display_ui_t *ui, uint8_t page_idx) {
    uint8_t i;
    ui->active_page = page_idx;
    for (i = 0u; i < 3u; i++) {
        if (i == page_idx) {
            lv_obj_clear_flag(ui->nav_indicators[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_set_style_text_color(ui->nav_labels[i], UI_COLOR_ACCENT, 0);
        } else {
            lv_obj_add_flag(ui->nav_indicators[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_set_style_text_color(ui->nav_labels[i], UI_COLOR_MUTED, 0);
        }
    }
}

static void on_tileview_changed(lv_event_t *e) {
    display_ui_t *ui = (display_ui_t *)lv_event_get_user_data(e);
    lv_obj_t *act = lv_tileview_get_tile_act(ui->tileview);
    if (act == ui->tile_status) {
        update_nav_highlight(ui, 0u);
    } else if (act == ui->tile_stats) {
        update_nav_highlight(ui, 1u);
    } else if (act == ui->tile_settings) {
        update_nav_highlight(ui, 2u);
    }
}

static void on_nav_btn_clicked(lv_event_t *e) {
    display_ui_t *ui = (display_ui_t *)lv_event_get_user_data(e);
    lv_obj_t *target = lv_event_get_target(e);
    uint8_t i;
    for (i = 0u; i < 3u; i++) {
        if (ui->nav_btns[i] == target) {
            lv_obj_set_tile_id(ui->tileview, i, 0, LV_ANIM_ON);
            update_nav_highlight(ui, i);
            break;
        }
    }
}

/* P1-1 / P1-2: Desktop Pet mood states */
enum {
    PET_MOOD_SLEEP = 0,
    PET_MOOD_IDLE = 1,
    PET_MOOD_CATCH = 2,
    PET_MOOD_THINK = 3,
    PET_MOOD_TYPING = 4,
    PET_MOOD_WAIT = 5,
    PET_MOOD_DONE = 6,
    PET_MOOD_ALERT = 7,
};

static void pet_update_visual(display_ui_t *ui) {
    uint32_t t;
    uint8_t mood;
    lv_color_t border_col = UI_COLOR_BORDER;
    lv_color_t eye_col = UI_COLOR_TEXT;
    lv_coord_t eye_w = 14;
    lv_coord_t eye_h = 20;
    lv_coord_t eye_dx = 0;
    lv_coord_t eye_dy = 0;

    if (ui == NULL || ui->pet_face == NULL) {
        return;
    }

    t = ui->pet_tick++;
    mood = ui->pet_mood;

    if (ui->pet_poke_ticks > 0u) {
        ui->pet_poke_ticks--;
        border_col = UI_COLOR_ACCENT;
        eye_col = UI_COLOR_ACCENT;
        eye_w = 18;
        eye_h = 7;
        eye_dy = -3;
        lv_obj_add_flag(ui->pet_doc_badge, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
    } else if (ui->pet_catch_ticks > 0u) {
        /* Cross-screen document drop-in catch animation */
        lv_coord_t drop_y = (lv_coord_t)(24 - (int)ui->pet_catch_ticks * 2);
        if (drop_y < 2) {
            drop_y = 2;
        }
        ui->pet_catch_ticks--;
        border_col = UI_COLOR_ACCENT;
        eye_col = UI_COLOR_TEXT;
        eye_w = 18;
        eye_h = 18;
        eye_dy = -4;
        lv_obj_clear_flag(ui->pet_doc_badge, LV_OBJ_FLAG_HIDDEN);
        lv_obj_set_pos(ui->pet_doc_badge, 43, drop_y);
        lv_obj_add_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(ui->pet_doc_badge, LV_OBJ_FLAG_HIDDEN);
        switch (mood) {
            case PET_MOOD_TYPING: {
                lv_coord_t bar_x = (lv_coord_t)(24 + (int)((t % 4u) * 10u));
                border_col = UI_COLOR_ACCENT;
                eye_col = UI_COLOR_TEXT;
                eye_w = 13;
                eye_h = (t % 14u == 0u) ? 4 : 18;
                eye_dx = ((t % 6u) < 3u) ? -2 : 2;
                eye_dy = 2;
                lv_obj_clear_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
                lv_obj_set_style_bg_color(ui->pet_accent_bar, UI_COLOR_ACCENT, 0);
                lv_obj_set_pos(ui->pet_accent_bar, bar_x, 58);
                break;
            }
            case PET_MOOD_THINK:
                border_col = UI_COLOR_ACCENT;
                eye_col = UI_COLOR_ACCENT;
                eye_w = 14;
                eye_h = 16;
                eye_dx = ((t / 4u) % 2u == 0u) ? 4 : -4;
                eye_dy = -4;
                lv_obj_add_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
                break;
            case PET_MOOD_WAIT:
                border_col = UI_COLOR_AMBER;
                eye_col = UI_COLOR_AMBER;
                eye_w = 18;
                eye_h = 6;
                lv_obj_add_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
                break;
            case PET_MOOD_DONE:
                border_col = UI_COLOR_GREEN;
                eye_col = UI_COLOR_GREEN;
                eye_w = 18;
                eye_h = 7;
                eye_dy = ((t % 6u) < 3u) ? -3 : -1;
                lv_obj_clear_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
                lv_obj_set_style_bg_color(ui->pet_accent_bar, UI_COLOR_GREEN, 0);
                lv_obj_set_pos(ui->pet_accent_bar, 38, 58);
                break;
            case PET_MOOD_ALERT:
                border_col = UI_COLOR_RED;
                eye_col = UI_COLOR_RED;
                eye_w = 16;
                eye_h = (t % 4u < 2u) ? 16 : 6;
                lv_obj_add_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
                break;
            case PET_MOOD_SLEEP:
                border_col = UI_COLOR_OFFLINE;
                eye_col = UI_COLOR_MUTED;
                eye_w = 18;
                eye_h = 3;
                eye_dy = 3;
                lv_obj_add_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
                break;
            case PET_MOOD_IDLE:
            default:
                border_col = UI_COLOR_BORDER;
                eye_col = UI_COLOR_TEXT;
                eye_w = 14;
                eye_h = (t % 22u == 0u) ? 3 : 18;
                eye_dx = ((t / 12u) % 3u == 1u) ? 3 : (((t / 12u) % 3u == 2u) ? -3 : 0);
                lv_obj_add_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);
                break;
        }
    }

    lv_obj_set_style_border_color(ui->pet_face, border_col, 0);
    lv_obj_set_size(ui->pet_eye_l, eye_w, eye_h);
    lv_obj_set_size(ui->pet_eye_r, eye_w, eye_h);
    lv_obj_set_style_bg_color(ui->pet_eye_l, eye_col, 0);
    lv_obj_set_style_bg_color(ui->pet_eye_r, eye_col, 0);
    lv_obj_align(ui->pet_eye_l, LV_ALIGN_CENTER, (lv_coord_t)(-20 + eye_dx), eye_dy);
    lv_obj_align(ui->pet_eye_r, LV_ALIGN_CENTER, (lv_coord_t)(20 + eye_dx), eye_dy);
}

static void on_pet_timer(lv_timer_t *timer) {
    display_ui_t *ui = (display_ui_t *)timer->user_data;
    pet_update_visual(ui);
}

static void on_pet_poked(lv_event_t *e) {
    display_ui_t *ui = (display_ui_t *)lv_event_get_user_data(e);
    if (ui != NULL) {
        ui->pet_poke_ticks = 7u; /* ~840ms happy poke reaction */
        pet_update_visual(ui);
    }
}

static void on_pause_resume_clicked(lv_event_t *e) {
    display_ui_t *ui = (display_ui_t *)lv_event_get_user_data(e);
    if (ui != NULL && ui->on_cmd != NULL) {
        ui->on_cmd(ui->cur_pause_action, DISPLAY_MODE_NONE, ui->user_ctx);
    }
}

static void on_cancel_clicked(lv_event_t *e) {
    display_ui_t *ui = (display_ui_t *)lv_event_get_user_data(e);
    if (ui != NULL && ui->on_cmd != NULL) {
        ui->on_cmd(DISPLAY_ACTION_CANCEL, DISPLAY_MODE_NONE, ui->user_ctx);
    }
}

static void on_mode_btn_clicked(lv_event_t *e) {
    display_ui_t *ui = (display_ui_t *)lv_event_get_user_data(e);
    lv_obj_t *target = lv_event_get_target(e);
    display_mode_t chosen = DISPLAY_MODE_NONE;

    if (target == ui->mode_btns[0]) {
        chosen = DISPLAY_MODE_CONSERVATIVE;
    } else if (target == ui->mode_btns[1]) {
        chosen = DISPLAY_MODE_STANDARD;
    } else if (target == ui->mode_btns[2]) {
        chosen = DISPLAY_MODE_DEEP;
    }

    if (ui != NULL && ui->on_cmd != NULL && chosen != DISPLAY_MODE_NONE) {
        ui->on_cmd(DISPLAY_ACTION_SET_MODE, chosen, ui->user_ctx);
    }
}

static lv_obj_t *create_topbar(lv_obj_t *parent) {
    lv_obj_t *bar = lv_obj_create(parent);
    lv_obj_set_size(bar, UI_SCREEN_W, UI_TOPBAR_H);
    lv_obj_align(bar, LV_ALIGN_TOP_MID, 0, 0);
    lv_obj_set_style_bg_color(bar, UI_COLOR_NAV_BG, 0);
    lv_obj_set_style_border_color(bar, UI_COLOR_BORDER, 0);
    lv_obj_set_style_border_side(bar, LV_BORDER_SIDE_BOTTOM, 0);
    lv_obj_set_style_border_width(bar, 1, 0);
    lv_obj_set_style_radius(bar, 0, 0);
    lv_obj_set_style_pad_hor(bar, 12, 0);
    lv_obj_set_style_pad_ver(bar, 0, 0);
    lv_obj_set_style_shadow_width(bar, 0, 0);
    lv_obj_clear_flag(bar, LV_OBJ_FLAG_SCROLLABLE);
    return bar;
}

static lv_obj_t *create_card(lv_obj_t *parent, lv_coord_t w, lv_coord_t h, lv_coord_t radius) {
    lv_obj_t *card = lv_obj_create(parent);
    lv_obj_set_size(card, w, h);
    lv_obj_set_style_bg_color(card, UI_COLOR_SURFACE, 0);
    lv_obj_set_style_border_color(card, UI_COLOR_BORDER, 0);
    lv_obj_set_style_border_width(card, 1, 0);
    lv_obj_set_style_radius(card, radius, 0);
    lv_obj_set_style_pad_all(card, 12, 0);
    lv_obj_set_style_shadow_width(card, 0, 0);
    lv_obj_clear_flag(card, LV_OBJ_FLAG_SCROLLABLE);
    return card;
}

static lv_obj_t *create_dot(lv_obj_t *parent, lv_coord_t size, lv_color_t color) {
    lv_obj_t *dot = lv_obj_create(parent);
    lv_obj_set_size(dot, size, size);
    lv_obj_set_style_radius(dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(dot, color, 0);
    lv_obj_set_style_border_width(dot, 0, 0);
    lv_obj_set_style_pad_all(dot, 0, 0);
    lv_obj_set_style_shadow_width(dot, 0, 0);
    lv_obj_clear_flag(dot, LV_OBJ_FLAG_SCROLLABLE);
    return dot;
}

static lv_obj_t *create_pill(lv_obj_t *parent,
                             lv_color_t bg,
                             lv_color_t border,
                             lv_color_t fg,
                             const char *text,
                             lv_obj_t **out_lbl) {
    lv_obj_t *pill = lv_obj_create(parent);
    lv_obj_set_size(pill, LV_SIZE_CONTENT, 22);
    lv_obj_set_style_bg_color(pill, bg, 0);
    lv_obj_set_style_border_color(pill, border, 0);
    lv_obj_set_style_border_width(pill, 1, 0);
    lv_obj_set_style_radius(pill, 11, 0);
    lv_obj_set_style_pad_hor(pill, 8, 0);
    lv_obj_set_style_pad_ver(pill, 1, 0);
    lv_obj_set_style_shadow_width(pill, 0, 0);
    lv_obj_clear_flag(pill, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *lbl = lv_label_create(pill);
    lv_label_set_text(lbl, text);
    lv_obj_set_style_text_color(lbl, fg, 0);
    lv_obj_center(lbl);
    if (out_lbl != NULL) {
        *out_lbl = lbl;
    }
    return pill;
}

static void build_page_status(display_ui_t *ui) {
    lv_obj_t *tile = ui->tile_status;
    lv_obj_t *topbar;

    lv_obj_set_style_pad_all(tile, 0, 0);
    lv_obj_clear_flag(tile, LV_OBJ_FLAG_SCROLLABLE);

    /* Top bar: Link dot + label (left) | Engine pill (right) */
    topbar = create_topbar(tile);

    ui->link_dot = create_dot(topbar, 7, UI_COLOR_OFFLINE);
    lv_obj_align(ui->link_dot, LV_ALIGN_LEFT_MID, 0, 0);

    ui->link_label = lv_label_create(topbar);
    lv_label_set_text(ui->link_label, "已离线");
    lv_obj_set_style_text_color(ui->link_label, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->link_label, LV_ALIGN_LEFT_MID, 13, 0);

    ui->engine_pill = create_pill(topbar,
                                  UI_COLOR_ELEVATED,
                                  UI_COLOR_BORDER,
                                  UI_COLOR_MUTED,
                                  "--",
                                  &ui->engine_label);
    lv_obj_align(ui->engine_pill, LV_ALIGN_RIGHT_MID, 0, 0);

    /* Core telemetry card (216x174) */
    ui->status_card = create_card(tile, 216, 174, 14);
    lv_obj_align(ui->status_card, LV_ALIGN_TOP_MID, 0, UI_TOPBAR_H + 10);

    ui->state_dot = create_dot(ui->status_card, 8, UI_COLOR_OFFLINE);
    lv_obj_align(ui->state_dot, LV_ALIGN_TOP_LEFT, 0, 5);

    ui->job_state_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->job_state_label, "空闲");
    lv_obj_set_style_text_color(ui->job_state_label, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->job_state_label, LV_ALIGN_TOP_LEFT, 14, 0);

    ui->job_mode_pill = create_pill(ui->status_card,
                                    UI_COLOR_ACCENT_SOFT,
                                    UI_COLOR_ACCENT,
                                    UI_COLOR_ACCENT,
                                    "空闲",
                                    &ui->job_mode_label);
    lv_obj_align(ui->job_mode_pill, LV_ALIGN_TOP_RIGHT, 0, -2);

    /* Hero Pet + Compact Telemetry Row (y=28..104) */
    ui->pet_face = lv_obj_create(ui->status_card);
    lv_obj_set_size(ui->pet_face, 108, 72);
    lv_obj_align(ui->pet_face, LV_ALIGN_TOP_LEFT, 0, 28);
    lv_obj_set_style_bg_color(ui->pet_face, UI_COLOR_ELEVATED, 0);
    lv_obj_set_style_border_color(ui->pet_face, UI_COLOR_BORDER, 0);
    lv_obj_set_style_border_width(ui->pet_face, 2, 0);
    lv_obj_set_style_radius(ui->pet_face, 18, 0);
    lv_obj_set_style_pad_all(ui->pet_face, 0, 0);
    lv_obj_set_style_shadow_width(ui->pet_face, 0, 0);
    lv_obj_clear_flag(ui->pet_face, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(ui->pet_face, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(ui->pet_face, on_pet_poked, LV_EVENT_CLICKED, ui);

    ui->pet_eye_l = lv_obj_create(ui->pet_face);
    lv_obj_set_size(ui->pet_eye_l, 14, 18);
    lv_obj_set_style_radius(ui->pet_eye_l, 6, 0);
    lv_obj_set_style_bg_color(ui->pet_eye_l, UI_COLOR_TEXT, 0);
    lv_obj_set_style_border_width(ui->pet_eye_l, 0, 0);
    lv_obj_clear_flag(ui->pet_eye_l, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(ui->pet_eye_l, LV_ALIGN_CENTER, -20, 0);

    ui->pet_eye_r = lv_obj_create(ui->pet_face);
    lv_obj_set_size(ui->pet_eye_r, 14, 18);
    lv_obj_set_style_radius(ui->pet_eye_r, 6, 0);
    lv_obj_set_style_bg_color(ui->pet_eye_r, UI_COLOR_TEXT, 0);
    lv_obj_set_style_border_width(ui->pet_eye_r, 0, 0);
    lv_obj_clear_flag(ui->pet_eye_r, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(ui->pet_eye_r, LV_ALIGN_CENTER, 20, 0);

    ui->pet_accent_bar = lv_obj_create(ui->pet_face);
    lv_obj_set_size(ui->pet_accent_bar, 26, 4);
    lv_obj_set_style_radius(ui->pet_accent_bar, 2, 0);
    lv_obj_set_style_bg_color(ui->pet_accent_bar, UI_COLOR_ACCENT, 0);
    lv_obj_set_style_border_width(ui->pet_accent_bar, 0, 0);
    lv_obj_clear_flag(ui->pet_accent_bar, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_flag(ui->pet_accent_bar, LV_OBJ_FLAG_HIDDEN);

    ui->pet_doc_badge = lv_obj_create(ui->pet_face);
    lv_obj_set_size(ui->pet_doc_badge, 22, 16);
    lv_obj_set_style_radius(ui->pet_doc_badge, 4, 0);
    lv_obj_set_style_bg_color(ui->pet_doc_badge, UI_COLOR_TEXT, 0);
    lv_obj_set_style_border_width(ui->pet_doc_badge, 0, 0);
    lv_obj_clear_flag(ui->pet_doc_badge, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_flag(ui->pet_doc_badge, LV_OBJ_FLAG_HIDDEN);

    /* Right side compact telemetry next to pet face */
    ui->pct_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->pct_label, "0%");
#if defined(LV_FONT_MONTSERRAT_22) && LV_FONT_MONTSERRAT_22
    lv_obj_set_style_text_font(ui->pct_label, &lv_font_montserrat_22, 0);
#endif
    lv_obj_set_style_text_color(ui->pct_label, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->pct_label, LV_ALIGN_TOP_RIGHT, 0, 30);

    ui->segment_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->segment_label, "0/0");
    lv_obj_set_style_text_color(ui->segment_label, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->segment_label, LV_ALIGN_TOP_RIGHT, 0, 58);

    ui->queue_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->queue_label, "排队 0");
    lv_obj_set_style_text_color(ui->queue_label, UI_COLOR_MUTED, 0);
    lv_obj_align(ui->queue_label, LV_ALIGN_TOP_RIGHT, 0, 78);

    /* Thick rounded progress bar */
    ui->progress_bar = lv_bar_create(ui->status_card);
    lv_obj_set_size(ui->progress_bar, 192, 8);
    lv_bar_set_range(ui->progress_bar, 0, 100);
    lv_bar_set_value(ui->progress_bar, 0, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(ui->progress_bar, UI_COLOR_ELEVATED, LV_PART_MAIN);
    lv_obj_set_style_bg_color(ui->progress_bar, UI_COLOR_ACCENT, LV_PART_INDICATOR);
    lv_obj_set_style_radius(ui->progress_bar, 4, LV_PART_MAIN);
    lv_obj_set_style_radius(ui->progress_bar, 4, LV_PART_INDICATOR);
    lv_obj_align(ui->progress_bar, LV_ALIGN_TOP_MID, 0, 108);

    /* Bottom speed row */
    lv_obj_t *speed_key = lv_label_create(ui->status_card);
    lv_label_set_text(speed_key, UI_LABEL_SEG_PROGRESS);
    lv_obj_set_style_text_color(speed_key, UI_COLOR_MUTED, 0);
    lv_obj_align(speed_key, LV_ALIGN_BOTTOM_LEFT, 0, 0);

    ui->speed_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->speed_label, "≈ 0.0 tok/s");
    lv_obj_set_style_text_color(ui->speed_label, UI_COLOR_GREEN, 0);
    lv_obj_align(ui->speed_label, LV_ALIGN_BOTTOM_RIGHT, 0, 0);

    /* Bottom dual tactile control buttons (103x44 each, soft tint + 1px accent border) */
    ui->btn_pause_resume = lv_btn_create(tile);
    lv_obj_set_size(ui->btn_pause_resume, 103, 44);
    lv_obj_align(ui->btn_pause_resume, LV_ALIGN_BOTTOM_LEFT, 12, -10);
    lv_obj_set_style_bg_color(ui->btn_pause_resume, UI_COLOR_ACCENT_SOFT, 0);
    lv_obj_set_style_border_color(ui->btn_pause_resume, UI_COLOR_ACCENT, 0);
    lv_obj_set_style_border_width(ui->btn_pause_resume, 1, 0);
    lv_obj_set_style_bg_color(ui->btn_pause_resume, UI_COLOR_ELEVATED, LV_STATE_DISABLED);
    lv_obj_set_style_border_color(ui->btn_pause_resume, UI_COLOR_BORDER, LV_STATE_DISABLED);
    lv_obj_set_style_radius(ui->btn_pause_resume, 12, 0);
    lv_obj_set_style_shadow_width(ui->btn_pause_resume, 0, 0);
    lv_obj_add_event_cb(ui->btn_pause_resume, on_pause_resume_clicked, LV_EVENT_CLICKED, ui);

    ui->btn_pause_resume_label = lv_label_create(ui->btn_pause_resume);
    lv_label_set_text(ui->btn_pause_resume_label, "暂停");
    lv_obj_set_style_text_color(ui->btn_pause_resume_label, UI_COLOR_ACCENT, 0);
    lv_obj_center(ui->btn_pause_resume_label);

    ui->btn_cancel = lv_btn_create(tile);
    lv_obj_set_size(ui->btn_cancel, 103, 44);
    lv_obj_align(ui->btn_cancel, LV_ALIGN_BOTTOM_RIGHT, -12, -10);
    lv_obj_set_style_bg_color(ui->btn_cancel, UI_COLOR_RED_SOFT, 0);
    lv_obj_set_style_border_color(ui->btn_cancel, UI_COLOR_RED, 0);
    lv_obj_set_style_border_width(ui->btn_cancel, 1, 0);
    lv_obj_set_style_bg_color(ui->btn_cancel, UI_COLOR_ELEVATED, LV_STATE_DISABLED);
    lv_obj_set_style_border_color(ui->btn_cancel, UI_COLOR_BORDER, LV_STATE_DISABLED);
    lv_obj_set_style_radius(ui->btn_cancel, 12, 0);
    lv_obj_set_style_shadow_width(ui->btn_cancel, 0, 0);
    lv_obj_add_event_cb(ui->btn_cancel, on_cancel_clicked, LV_EVENT_CLICKED, ui);

    ui->btn_cancel_label = lv_label_create(ui->btn_cancel);
    lv_label_set_text(ui->btn_cancel_label, "取消");
    lv_obj_set_style_text_color(ui->btn_cancel_label, UI_COLOR_RED, 0);
    lv_obj_center(ui->btn_cancel_label);
}

static lv_obj_t *create_metric_tile(lv_obj_t *parent,
                                    const char *title,
                                    lv_color_t accent_bar_color,
                                    lv_coord_t x,
                                    lv_coord_t y,
                                    bool use_large_ascii_font,
                                    lv_obj_t **out_val) {
    lv_obj_t *card = create_card(parent, 103, 102, 14);
    lv_obj_set_pos(card, x, y);
    lv_obj_set_style_pad_all(card, 10, 0);

    lv_obj_t *bar = lv_obj_create(card);
    lv_obj_set_size(bar, 3, 12);
    lv_obj_set_style_radius(bar, 2, 0);
    lv_obj_set_style_bg_color(bar, accent_bar_color, 0);
    lv_obj_set_style_border_width(bar, 0, 0);
    lv_obj_set_style_pad_all(bar, 0, 0);
    lv_obj_set_style_shadow_width(bar, 0, 0);
    lv_obj_align(bar, LV_ALIGN_TOP_LEFT, 0, 3);

    lv_obj_t *k = lv_label_create(card);
    lv_label_set_text(k, title);
    lv_obj_set_style_text_color(k, UI_COLOR_MUTED, 0);
    lv_obj_align(k, LV_ALIGN_TOP_LEFT, 9, 0);

    lv_obj_t *v = lv_label_create(card);
    lv_label_set_text(v, "--");
    lv_obj_set_style_text_color(v, UI_COLOR_TEXT, 0);
    if (use_large_ascii_font) {
#if defined(LV_FONT_MONTSERRAT_22) && LV_FONT_MONTSERRAT_22
        lv_obj_set_style_text_font(v, &lv_font_montserrat_22, 0);
#endif
    }
    lv_obj_align(v, LV_ALIGN_BOTTOM_LEFT, 0, -4);

    *out_val = v;
    return card;
}

static void build_page_stats(display_ui_t *ui) {
    lv_obj_t *tile = ui->tile_stats;
    lv_obj_t *topbar;

    lv_obj_set_style_pad_all(tile, 0, 0);
    lv_obj_clear_flag(tile, LV_OBJ_FLAG_SCROLLABLE);

    topbar = create_topbar(tile);
    lv_obj_t *title = lv_label_create(topbar);
    lv_label_set_text(title, UI_LABEL_TITLE_STATS);
    lv_obj_set_style_text_color(title, UI_COLOR_TEXT, 0);
    lv_obj_align(title, LV_ALIGN_LEFT_MID, 0, 0);

    ui->stats_container = lv_obj_create(tile);
    lv_obj_set_size(ui->stats_container, 216, 214);
    lv_obj_align(ui->stats_container, LV_ALIGN_TOP_MID, 0, UI_TOPBAR_H + 12);
    lv_obj_set_style_bg_opa(ui->stats_container, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(ui->stats_container, 0, 0);
    lv_obj_set_style_pad_all(ui->stats_container, 0, 0);
    lv_obj_clear_flag(ui->stats_container, LV_OBJ_FLAG_SCROLLABLE);

    create_metric_tile(ui->stats_container, UI_LABEL_STAT_JOBS,      UI_COLOR_ACCENT, 0,   0,   false, &ui->val_total_jobs);
    create_metric_tile(ui->stats_container, UI_LABEL_STAT_CHARS,     UI_COLOR_GREEN,  113, 0,   false, &ui->val_total_chars);
    create_metric_tile(ui->stats_container, UI_LABEL_STAT_AVG_SPEED, UI_COLOR_AMBER,  0,   112, false, &ui->val_avg_speed);
    create_metric_tile(ui->stats_container, UI_LABEL_STAT_LAST_DUR,  UI_COLOR_ACCENT, 113, 112, true,  &ui->val_last_duration);
}

static void build_page_settings(display_ui_t *ui) {
    static const char *const k_mode_names[3] = {
        UI_LABEL_MODE_CONSERVATIVE,
        UI_LABEL_MODE_STANDARD,
        UI_LABEL_MODE_DEEP
    };
    lv_obj_t *tile = ui->tile_settings;
    lv_obj_t *topbar;
    uint8_t i;

    lv_obj_set_style_pad_all(tile, 0, 0);
    lv_obj_clear_flag(tile, LV_OBJ_FLAG_SCROLLABLE);

    topbar = create_topbar(tile);
    lv_obj_t *hdr = lv_label_create(topbar);
    lv_label_set_text(hdr, UI_LABEL_SECTION_MODE);
    lv_obj_set_style_text_color(hdr, UI_COLOR_TEXT, 0);
    lv_obj_align(hdr, LV_ALIGN_LEFT_MID, 0, 0);

    ui->mode_hint_label = lv_label_create(topbar);
    lv_label_set_text(ui->mode_hint_label, "");
    lv_obj_set_style_text_color(ui->mode_hint_label, UI_COLOR_GREEN, 0);
    lv_obj_align(ui->mode_hint_label, LV_ALIGN_RIGHT_MID, 0, 0);
    lv_obj_add_flag(ui->mode_hint_label, LV_OBJ_FLAG_HIDDEN);

    ui->settings_container = lv_obj_create(tile);
    lv_obj_set_size(ui->settings_container, 216, 220);
    lv_obj_align(ui->settings_container, LV_ALIGN_TOP_MID, 0, UI_TOPBAR_H + 10);
    lv_obj_set_style_bg_opa(ui->settings_container, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(ui->settings_container, 0, 0);
    lv_obj_set_style_pad_all(ui->settings_container, 0, 0);
    lv_obj_clear_flag(ui->settings_container, LV_OBJ_FLAG_SCROLLABLE);

    for (i = 0u; i < 3u; i++) {
        lv_obj_t *btn = lv_btn_create(ui->settings_container);
        lv_obj_set_size(btn, 216, 40);
        lv_obj_set_pos(btn, 0, (lv_coord_t)(i * 48));
        lv_obj_set_style_bg_color(btn, UI_COLOR_SURFACE, 0);
        lv_obj_set_style_border_color(btn, UI_COLOR_BORDER, 0);
        lv_obj_set_style_border_width(btn, 1, 0);
        lv_obj_set_style_radius(btn, 10, 0);
        lv_obj_set_style_pad_hor(btn, 12, 0);
        lv_obj_set_style_shadow_width(btn, 0, 0);
        lv_obj_add_event_cb(btn, on_mode_btn_clicked, LV_EVENT_CLICKED, ui);

        lv_obj_t *lbl = lv_label_create(btn);
        lv_label_set_text(lbl, k_mode_names[i]);
        lv_obj_set_style_text_color(lbl, UI_COLOR_TEXT, 0);
        lv_obj_align(lbl, LV_ALIGN_LEFT_MID, 0, 0);

        lv_obj_t *radio = lv_obj_create(btn);
        lv_obj_set_size(radio, 12, 12);
        lv_obj_set_style_radius(radio, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_bg_opa(radio, LV_OPA_TRANSP, 0);
        lv_obj_set_style_border_color(radio, UI_COLOR_DIM, 0);
        lv_obj_set_style_border_width(radio, 2, 0);
        lv_obj_set_style_pad_all(radio, 0, 0);
        lv_obj_set_style_shadow_width(radio, 0, 0);
        lv_obj_clear_flag(radio, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_align(radio, LV_ALIGN_RIGHT_MID, 0, 0);

        ui->mode_btns[i] = btn;
        ui->mode_labels[i] = lbl;
        ui->mode_radios[i] = radio;
    }

    /* Compact connection info card */
    lv_obj_t *info_card = create_card(ui->settings_container, 216, 72, 12);
    lv_obj_set_pos(info_card, 0, 148);
    lv_obj_set_style_pad_hor(info_card, 12, 0);
    lv_obj_set_style_pad_ver(info_card, 10, 0);

    lv_obj_t *k_tr = lv_label_create(info_card);
    lv_label_set_text(k_tr, UI_LABEL_TRANSPORT_KEY);
    lv_obj_set_style_text_color(k_tr, UI_COLOR_MUTED, 0);
    lv_obj_align(k_tr, LV_ALIGN_TOP_LEFT, 0, 2);

    ui->val_transport = lv_label_create(info_card);
    lv_label_set_text(ui->val_transport, "USB串口");
    lv_obj_set_style_text_color(ui->val_transport, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->val_transport, LV_ALIGN_TOP_RIGHT, 0, 2);

    lv_obj_t *k_ip = lv_label_create(info_card);
    lv_label_set_text(k_ip, UI_LABEL_NODE_IP_KEY);
    lv_obj_set_style_text_color(k_ip, UI_COLOR_MUTED, 0);
    lv_obj_align(k_ip, LV_ALIGN_BOTTOM_LEFT, 0, -2);

    ui->val_node_ip = lv_label_create(info_card);
    lv_label_set_text(ui->val_node_ip, "--");
    lv_obj_set_style_text_color(ui->val_node_ip, UI_COLOR_ACCENT, 0);
    lv_obj_align(ui->val_node_ip, LV_ALIGN_BOTTOM_RIGHT, 0, -2);
}

static void build_nav_bar(display_ui_t *ui, lv_obj_t *scr) {
    static const char *const k_nav_names[3] = {
        UI_LABEL_NAV_STATUS,
        UI_LABEL_NAV_STATS,
        UI_LABEL_NAV_SETTINGS
    };
    lv_obj_t *nav = lv_obj_create(scr);
    uint8_t i;

    lv_obj_set_size(nav, UI_SCREEN_W, UI_NAV_H);
    lv_obj_align(nav, LV_ALIGN_BOTTOM_MID, 0, 0);
    lv_obj_set_style_bg_color(nav, UI_COLOR_NAV_BG, 0);
    lv_obj_set_style_border_color(nav, UI_COLOR_BORDER, 0);
    lv_obj_set_style_border_side(nav, LV_BORDER_SIDE_TOP, 0);
    lv_obj_set_style_border_width(nav, 1, 0);
    lv_obj_set_style_radius(nav, 0, 0);
    lv_obj_set_style_pad_all(nav, 0, 0);
    lv_obj_set_style_shadow_width(nav, 0, 0);
    lv_obj_clear_flag(nav, LV_OBJ_FLAG_SCROLLABLE);

    for (i = 0u; i < 3u; i++) {
        lv_obj_t *btn = lv_btn_create(nav);
        lv_obj_set_size(btn, 80, UI_NAV_H - 1);
        lv_obj_set_pos(btn, (lv_coord_t)(i * 80), 0);
        lv_obj_set_style_bg_opa(btn, LV_OPA_TRANSP, 0);
        lv_obj_set_style_border_width(btn, 0, 0);
        lv_obj_set_style_radius(btn, 0, 0);
        lv_obj_set_style_pad_all(btn, 0, 0);
        lv_obj_set_style_shadow_width(btn, 0, 0);
        lv_obj_add_event_cb(btn, on_nav_btn_clicked, LV_EVENT_CLICKED, ui);

        lv_obj_t *ind = lv_obj_create(btn);
        lv_obj_set_size(ind, 32, 3);
        lv_obj_set_style_radius(ind, 2, 0);
        lv_obj_set_style_bg_color(ind, UI_COLOR_ACCENT, 0);
        lv_obj_set_style_border_width(ind, 0, 0);
        lv_obj_set_style_pad_all(ind, 0, 0);
        lv_obj_set_style_shadow_width(ind, 0, 0);
        lv_obj_clear_flag(ind, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_align(ind, LV_ALIGN_TOP_MID, 0, 0);

        lv_obj_t *lbl = lv_label_create(btn);
        lv_label_set_text(lbl, k_nav_names[i]);
        lv_obj_align(lbl, LV_ALIGN_CENTER, 0, 2);

        ui->nav_btns[i] = btn;
        ui->nav_labels[i] = lbl;
        ui->nav_indicators[i] = ind;
    }

    update_nav_highlight(ui, 0u);
}

static void set_btn_enabled(lv_obj_t *btn, bool enabled) {
    if (enabled) {
        lv_obj_clear_state(btn, LV_STATE_DISABLED);
    } else {
        lv_obj_add_state(btn, LV_STATE_DISABLED);
    }
}

void display_ui_init(display_ui_t *ui, display_ui_cmd_cb_t on_cmd, void *user_ctx) {
    lv_obj_t *scr;
    display_state_t init_state;

    if (ui == NULL) {
        return;
    }
    memset(ui, 0, sizeof(*ui));
    ui->on_cmd = on_cmd;
    ui->user_ctx = user_ctx;
    ui->cur_pause_action = DISPLAY_ACTION_PAUSE;

    scr = lv_scr_act();
    lv_obj_set_style_bg_color(scr, UI_COLOR_BG, 0);
    lv_obj_set_style_text_font(scr, &ui_font_zh_16, 0);
    lv_obj_set_style_text_color(scr, UI_COLOR_TEXT, 0);
    lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

    /* Horizontal swipeable 3-page tileview */
    ui->tileview = lv_tileview_create(scr);
    lv_obj_set_size(ui->tileview, UI_SCREEN_W, UI_BODY_H);
    lv_obj_align(ui->tileview, LV_ALIGN_TOP_MID, 0, 0);
    lv_obj_set_style_bg_color(ui->tileview, UI_COLOR_BG, 0);
    lv_obj_set_scrollbar_mode(ui->tileview, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(ui->tileview, on_tileview_changed, LV_EVENT_VALUE_CHANGED, ui);

    ui->tile_status   = lv_tileview_add_tile(ui->tileview, 0, 0, LV_DIR_RIGHT);
    ui->tile_stats    = lv_tileview_add_tile(ui->tileview, 1, 0, LV_DIR_LEFT | LV_DIR_RIGHT);
    ui->tile_settings = lv_tileview_add_tile(ui->tileview, 2, 0, LV_DIR_LEFT);

    build_page_status(ui);
    build_page_stats(ui);
    build_page_settings(ui);
    build_nav_bar(ui, scr);

    display_state_init(&init_state);
    ui->prev_job_state = DISPLAY_JOB_IDLE;
    ui->pet_mood = PET_MOOD_SLEEP;
    ui->pet_timer = lv_timer_create(on_pet_timer, 120u, ui);
    display_ui_apply_state(ui, &init_state);
}

void display_ui_apply_state(display_ui_t *ui, const display_state_t *state) {
    display_ui_viewmodel_t vm;
    char pct_buf[8];
    lv_opa_t content_opa;
    uint8_t i;
    bool is_active_job;

    if (ui == NULL || state == NULL) {
        return;
    }

    display_ui_build_viewmodel(state, &vm);
    ui->cur_pause_action = vm.pause_resume_action;
    content_opa = vm.offline_dimmed ? LV_OPA_50 : LV_OPA_COVER;
    is_active_job = (vm.job_state == DISPLAY_JOB_RUNNING ||
                     vm.job_state == DISPLAY_JOB_PAUSING ||
                     vm.job_state == DISPLAY_JOB_PAUSED ||
                     vm.job_state == DISPLAY_JOB_QUEUED);

    /* Update 8-state desktop pet mood from authoritative system state */
    if (!vm.link_online) {
        ui->pet_mood = PET_MOOD_SLEEP;
    } else if (vm.engine_state == DISPLAY_ENGINE_ERROR ||
               vm.job_state == DISPLAY_JOB_FAILED) {
        ui->pet_mood = PET_MOOD_ALERT;
    } else if (vm.job_state == DISPLAY_JOB_RUNNING) {
        if (ui->prev_job_state == DISPLAY_JOB_IDLE ||
            ui->prev_job_state == DISPLAY_JOB_COMPLETED ||
            ui->prev_job_state == DISPLAY_JOB_CANCELLED) {
            ui->pet_catch_ticks = 10u; /* ~1.2s cross-screen document catch */
        }
        ui->pet_mood = PET_MOOD_TYPING;
    } else if (vm.job_state == DISPLAY_JOB_QUEUED) {
        if (ui->prev_job_state == DISPLAY_JOB_IDLE) {
            ui->pet_catch_ticks = 10u;
        }
        ui->pet_mood = PET_MOOD_THINK;
    } else if (vm.job_state == DISPLAY_JOB_PAUSING ||
               vm.job_state == DISPLAY_JOB_PAUSED) {
        ui->pet_mood = PET_MOOD_WAIT;
    } else if (vm.job_state == DISPLAY_JOB_COMPLETED) {
        ui->pet_mood = PET_MOOD_DONE;
    } else {
        ui->pet_mood = PET_MOOD_IDLE;
    }
    ui->prev_job_state = vm.job_state;
    pet_update_visual(ui);

    /* Page 1: Top bar link dot & engine pill */
    lv_label_set_text(ui->link_label, vm.link_text);
    lv_obj_set_style_bg_color(ui->link_dot,
                              vm.link_online ? UI_COLOR_GREEN : UI_COLOR_OFFLINE, 0);

    lv_label_set_text(ui->engine_label, vm.engine_text);
    if (!vm.link_online) {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_ELEVATED, 0);
        lv_obj_set_style_border_color(ui->engine_pill, UI_COLOR_BORDER, 0);
        lv_obj_set_style_text_color(ui->engine_label, UI_COLOR_MUTED, 0);
    } else if (vm.engine_state == DISPLAY_ENGINE_READY) {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_GREEN_SOFT, 0);
        lv_obj_set_style_border_color(ui->engine_pill, UI_COLOR_GREEN, 0);
        lv_obj_set_style_text_color(ui->engine_label, UI_COLOR_GREEN, 0);
    } else if (vm.engine_state == DISPLAY_ENGINE_LOADING) {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_AMBER_SOFT, 0);
        lv_obj_set_style_border_color(ui->engine_pill, UI_COLOR_AMBER, 0);
        lv_obj_set_style_text_color(ui->engine_label, UI_COLOR_AMBER, 0);
    } else if (vm.engine_state == DISPLAY_ENGINE_ERROR) {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_RED_SOFT, 0);
        lv_obj_set_style_border_color(ui->engine_pill, UI_COLOR_RED, 0);
        lv_obj_set_style_text_color(ui->engine_label, UI_COLOR_RED, 0);
    } else {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_ELEVATED, 0);
        lv_obj_set_style_border_color(ui->engine_pill, UI_COLOR_BORDER, 0);
        lv_obj_set_style_text_color(ui->engine_label, UI_COLOR_MUTED, 0);
    }

    /* Page 1: Core telemetry card */
    lv_obj_set_style_opa(ui->status_card, content_opa, 0);
    lv_label_set_text(ui->job_state_label, vm.job_state_text);
    if (vm.job_state == DISPLAY_JOB_RUNNING) {
        lv_obj_set_style_bg_color(ui->state_dot, UI_COLOR_ACCENT, 0);
        lv_obj_set_style_text_color(ui->pct_label, UI_COLOR_TEXT, 0);
    } else if (vm.job_state == DISPLAY_JOB_PAUSED || vm.job_state == DISPLAY_JOB_PAUSING) {
        lv_obj_set_style_bg_color(ui->state_dot, UI_COLOR_AMBER, 0);
        lv_obj_set_style_text_color(ui->pct_label, UI_COLOR_AMBER, 0);
    } else if (vm.job_state == DISPLAY_JOB_FAILED || vm.job_state == DISPLAY_JOB_CANCELLED) {
        lv_obj_set_style_bg_color(ui->state_dot, UI_COLOR_RED, 0);
        lv_obj_set_style_text_color(ui->pct_label, UI_COLOR_RED, 0);
    } else if (vm.job_state == DISPLAY_JOB_COMPLETED) {
        lv_obj_set_style_bg_color(ui->state_dot, UI_COLOR_GREEN, 0);
        lv_obj_set_style_text_color(ui->pct_label, UI_COLOR_GREEN, 0);
    } else {
        lv_obj_set_style_bg_color(ui->state_dot, UI_COLOR_OFFLINE, 0);
        lv_obj_set_style_text_color(ui->pct_label, UI_COLOR_DIM, 0);
    }

    lv_label_set_text(ui->job_mode_label, vm.job_mode_badge);
    lv_obj_set_style_bg_color(ui->job_mode_pill,
                              is_active_job ? UI_COLOR_ACCENT_SOFT : UI_COLOR_ELEVATED, 0);
    lv_obj_set_style_border_color(ui->job_mode_pill,
                                  is_active_job ? UI_COLOR_ACCENT : UI_COLOR_BORDER, 0);
    lv_obj_set_style_text_color(ui->job_mode_label,
                                is_active_job ? UI_COLOR_ACCENT : UI_COLOR_MUTED, 0);

    lv_bar_set_value(ui->progress_bar, vm.progress_pct, LV_ANIM_OFF);
    lv_label_set_text(ui->segment_label, vm.segment_text);
    snprintf(pct_buf, sizeof(pct_buf), "%u%%", (unsigned int)vm.progress_pct);
    lv_label_set_text(ui->pct_label, pct_buf);
    lv_label_set_text(ui->queue_label, vm.queue_text);
    lv_label_set_text(ui->speed_label, vm.speed_text);
    lv_obj_set_style_text_color(ui->speed_label,
                                is_active_job ? UI_COLOR_GREEN : UI_COLOR_DIM, 0);

    lv_label_set_text(ui->btn_pause_resume_label, vm.pause_resume_text);
    set_btn_enabled(ui->btn_pause_resume, vm.pause_resume_enabled);
    lv_obj_set_style_text_color(ui->btn_pause_resume_label,
                                vm.pause_resume_enabled ? UI_COLOR_ACCENT : UI_COLOR_DIM, 0);

    set_btn_enabled(ui->btn_cancel, vm.cancel_enabled);
    lv_obj_set_style_text_color(ui->btn_cancel_label,
                                vm.cancel_enabled ? UI_COLOR_RED : UI_COLOR_DIM, 0);

    /* Page 2: History stats */
    lv_obj_set_style_opa(ui->stats_container, content_opa, 0);
    lv_label_set_text(ui->val_total_jobs, vm.total_jobs_text);
    lv_label_set_text(ui->val_total_chars, vm.total_chars_text);
    lv_label_set_text(ui->val_avg_speed, vm.avg_speed_text);
    lv_label_set_text(ui->val_last_duration, vm.last_duration_text);

    /* Page 3: Settings & default mode */
    lv_obj_set_style_opa(ui->settings_container, content_opa, 0);
    for (i = 0u; i < 3u; i++) {
        display_mode_t btn_mode = (display_mode_t)(DISPLAY_MODE_CONSERVATIVE + i);
        bool selected = (vm.selected_mode == btn_mode);
        set_btn_enabled(ui->mode_btns[i], vm.mode_buttons_enabled);
        lv_obj_set_style_bg_color(ui->mode_btns[i],
                                  selected ? UI_COLOR_ACCENT_SOFT : UI_COLOR_SURFACE, 0);
        lv_obj_set_style_border_color(ui->mode_btns[i],
                                      selected ? UI_COLOR_ACCENT : UI_COLOR_BORDER, 0);
        lv_obj_set_style_border_width(ui->mode_btns[i], selected ? 2 : 1, 0);
        lv_obj_set_style_text_color(ui->mode_labels[i],
                                    selected ? UI_COLOR_ACCENT : UI_COLOR_TEXT, 0);
        lv_obj_set_style_bg_opa(ui->mode_radios[i],
                                selected ? LV_OPA_COVER : LV_OPA_TRANSP, 0);
        lv_obj_set_style_bg_color(ui->mode_radios[i], UI_COLOR_ACCENT, 0);
        lv_obj_set_style_border_color(ui->mode_radios[i],
                                      selected ? UI_COLOR_ACCENT : UI_COLOR_DIM, 0);
    }

    if (vm.mode_hint_visible) {
        lv_label_set_text(ui->mode_hint_label, vm.mode_hint_text);
        lv_obj_clear_flag(ui->mode_hint_label, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(ui->mode_hint_label, LV_OBJ_FLAG_HIDDEN);
    }

    lv_label_set_text(ui->val_transport, vm.transport_text);
    lv_label_set_text(ui->val_node_ip, vm.node_ip_text);
}

#endif /* ESP_PLATFORM || LV_LVGL_H_INCLUDE_SIMPLE */
