#include "display_ui.h"

#if defined(ESP_PLATFORM) || defined(LV_LVGL_H_INCLUDE_SIMPLE)

#include "ui_font_zh_16.h"

#include <stdio.h>
#include <string.h>

/* Color palette: high-contrast dark slate theme for 2.0" IPS 240x320 LCD */
#define UI_COLOR_BG          lv_color_hex(0x0F172A)
#define UI_COLOR_CARD        lv_color_hex(0x1E293B)
#define UI_COLOR_BORDER      lv_color_hex(0x334155)
#define UI_COLOR_TEXT        lv_color_hex(0xF8FAFC)
#define UI_COLOR_MUTED       lv_color_hex(0x94A3B8)
#define UI_COLOR_GREEN       lv_color_hex(0x10B981)
#define UI_COLOR_AMBER       lv_color_hex(0xF59E0B)
#define UI_COLOR_RED         lv_color_hex(0xEF4444)
#define UI_COLOR_BLUE        lv_color_hex(0x3B82F6)
#define UI_COLOR_OFFLINE     lv_color_hex(0x475569)
#define UI_COLOR_NAV_BG      lv_color_hex(0x0B1120)

#define UI_SCREEN_W          240
#define UI_SCREEN_H          320
#define UI_NAV_H             44
#define UI_BODY_H            (UI_SCREEN_H - UI_NAV_H)

static void update_nav_highlight(display_ui_t *ui, uint8_t page_idx) {
    uint8_t i;
    ui->active_page = page_idx;
    for (i = 0u; i < 3u; i++) {
        if (i == page_idx) {
            lv_obj_set_style_bg_color(ui->nav_btns[i], UI_COLOR_BLUE, 0);
            lv_obj_set_style_text_color(ui->nav_btns[i], UI_COLOR_TEXT, 0);
        } else {
            lv_obj_set_style_bg_color(ui->nav_btns[i], UI_COLOR_NAV_BG, 0);
            lv_obj_set_style_text_color(ui->nav_btns[i], UI_COLOR_MUTED, 0);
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

static lv_obj_t *create_card(lv_obj_t *parent, lv_coord_t w, lv_coord_t h) {
    lv_obj_t *card = lv_obj_create(parent);
    lv_obj_set_size(card, w, h);
    lv_obj_set_style_bg_color(card, UI_COLOR_CARD, 0);
    lv_obj_set_style_border_color(card, UI_COLOR_BORDER, 0);
    lv_obj_set_style_border_width(card, 1, 0);
    lv_obj_set_style_radius(card, 10, 0);
    lv_obj_set_style_pad_all(card, 8, 0);
    lv_obj_clear_flag(card, LV_OBJ_FLAG_SCROLLABLE);
    return card;
}

static lv_obj_t *create_pill(lv_obj_t *parent, lv_color_t bg, const char *text, lv_obj_t **out_lbl) {
    lv_obj_t *pill = lv_obj_create(parent);
    lv_obj_set_size(pill, LV_SIZE_CONTENT, 24);
    lv_obj_set_style_bg_color(pill, bg, 0);
    lv_obj_set_style_border_width(pill, 0, 0);
    lv_obj_set_style_radius(pill, 12, 0);
    lv_obj_set_style_pad_hor(pill, 8, 0);
    lv_obj_set_style_pad_ver(pill, 2, 0);
    lv_obj_clear_flag(pill, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *lbl = lv_label_create(pill);
    lv_label_set_text(lbl, text);
    lv_obj_set_style_text_color(lbl, UI_COLOR_TEXT, 0);
    lv_obj_center(lbl);
    if (out_lbl != NULL) {
        *out_lbl = lbl;
    }
    return pill;
}

static void build_page_status(display_ui_t *ui) {
    lv_obj_t *tile = ui->tile_status;
    lv_obj_set_style_pad_all(tile, 8, 0);
    lv_obj_clear_flag(tile, LV_OBJ_FLAG_SCROLLABLE);

    /* Top bar: separate Link pill & Engine pill */
    ui->link_pill = create_pill(tile, UI_COLOR_OFFLINE, "已离线", &ui->link_label);
    lv_obj_align(ui->link_pill, LV_ALIGN_TOP_LEFT, 0, 0);

    ui->engine_pill = create_pill(tile, UI_COLOR_OFFLINE, "--", &ui->engine_label);
    lv_obj_align(ui->engine_pill, LV_ALIGN_TOP_RIGHT, 0, 0);

    /* Banner line: e.g. "已连接 · 引擎未就绪" */
    ui->banner_label = lv_label_create(tile);
    lv_label_set_text(ui->banner_label, "已离线 · 保留末次状态");
    lv_obj_set_style_text_color(ui->banner_label, UI_COLOR_MUTED, 0);
    lv_obj_align(ui->banner_label, LV_ALIGN_TOP_MID, 0, 30);

    /* Middle status card */
    ui->status_card = create_card(tile, 224, 152);
    lv_obj_align(ui->status_card, LV_ALIGN_TOP_MID, 0, 54);

    ui->job_state_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->job_state_label, "空闲");
    lv_obj_set_style_text_color(ui->job_state_label, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->job_state_label, LV_ALIGN_TOP_LEFT, 2, 2);

    /* Locked job_mode badge */
    ui->job_mode_pill = create_pill(ui->status_card, UI_COLOR_BLUE, "空闲", &ui->job_mode_label);
    lv_obj_align(ui->job_mode_pill, LV_ALIGN_TOP_RIGHT, 0, 0);

    /* Segment progress bar */
    lv_obj_t *seg_hdr = lv_label_create(ui->status_card);
    lv_label_set_text(seg_hdr, UI_LABEL_SEG_PROGRESS);
    lv_obj_set_style_text_color(seg_hdr, UI_COLOR_MUTED, 0);
    lv_obj_align(seg_hdr, LV_ALIGN_TOP_LEFT, 2, 36);

    ui->segment_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->segment_label, "0/0");
    lv_obj_set_style_text_color(ui->segment_label, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->segment_label, LV_ALIGN_TOP_RIGHT, -2, 36);

    ui->progress_bar = lv_bar_create(ui->status_card);
    lv_obj_set_size(ui->progress_bar, 204, 14);
    lv_bar_set_range(ui->progress_bar, 0, 100);
    lv_bar_set_value(ui->progress_bar, 0, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(ui->progress_bar, UI_COLOR_BORDER, LV_PART_MAIN);
    lv_obj_set_style_bg_color(ui->progress_bar, UI_COLOR_BLUE, LV_PART_INDICATOR);
    lv_obj_set_style_radius(ui->progress_bar, 7, LV_PART_MAIN);
    lv_obj_set_style_radius(ui->progress_bar, 7, LV_PART_INDICATOR);
    lv_obj_align(ui->progress_bar, LV_ALIGN_TOP_MID, 0, 62);

    ui->pct_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->pct_label, "0%");
    lv_obj_set_style_text_color(ui->pct_label, UI_COLOR_MUTED, 0);
    lv_obj_align(ui->pct_label, LV_ALIGN_TOP_RIGHT, -2, 82);

    /* Queue & estimated speed */
    ui->queue_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->queue_label, "排队 0");
    lv_obj_set_style_text_color(ui->queue_label, UI_COLOR_MUTED, 0);
    lv_obj_align(ui->queue_label, LV_ALIGN_BOTTOM_LEFT, 2, -2);

    ui->speed_label = lv_label_create(ui->status_card);
    lv_label_set_text(ui->speed_label, "≈ 0.0 tok/s");
    lv_obj_set_style_text_color(ui->speed_label, UI_COLOR_GREEN, 0);
    lv_obj_align(ui->speed_label, LV_ALIGN_BOTTOM_RIGHT, -2, -2);

    /* Bottom control buttons: Pause/Resume + Cancel */
    ui->btn_pause_resume = lv_btn_create(tile);
    lv_obj_set_size(ui->btn_pause_resume, 108, 42);
    lv_obj_align(ui->btn_pause_resume, LV_ALIGN_BOTTOM_LEFT, 0, -2);
    lv_obj_set_style_bg_color(ui->btn_pause_resume, UI_COLOR_BLUE, 0);
    lv_obj_set_style_bg_color(ui->btn_pause_resume, UI_COLOR_OFFLINE, LV_STATE_DISABLED);
    lv_obj_set_style_radius(ui->btn_pause_resume, 8, 0);
    lv_obj_add_event_cb(ui->btn_pause_resume, on_pause_resume_clicked, LV_EVENT_CLICKED, ui);

    ui->btn_pause_resume_label = lv_label_create(ui->btn_pause_resume);
    lv_label_set_text(ui->btn_pause_resume_label, "暂停");
    lv_obj_center(ui->btn_pause_resume_label);

    ui->btn_cancel = lv_btn_create(tile);
    lv_obj_set_size(ui->btn_cancel, 108, 42);
    lv_obj_align(ui->btn_cancel, LV_ALIGN_BOTTOM_RIGHT, 0, -2);
    lv_obj_set_style_bg_color(ui->btn_cancel, UI_COLOR_RED, 0);
    lv_obj_set_style_bg_color(ui->btn_cancel, UI_COLOR_OFFLINE, LV_STATE_DISABLED);
    lv_obj_set_style_radius(ui->btn_cancel, 8, 0);
    lv_obj_add_event_cb(ui->btn_cancel, on_cancel_clicked, LV_EVENT_CLICKED, ui);

    lv_obj_t *cancel_lbl = lv_label_create(ui->btn_cancel);
    lv_label_set_text(cancel_lbl, "取消");
    lv_obj_center(cancel_lbl);
}

static lv_obj_t *create_metric_tile(lv_obj_t *parent,
                                    const char *title,
                                    lv_coord_t x,
                                    lv_coord_t y,
                                    lv_obj_t **out_val) {
    lv_obj_t *card = create_card(parent, 108, 96);
    lv_obj_set_pos(card, x, y);

    lv_obj_t *k = lv_label_create(card);
    lv_label_set_text(k, title);
    lv_obj_set_style_text_color(k, UI_COLOR_MUTED, 0);
    lv_obj_align(k, LV_ALIGN_TOP_LEFT, 2, 4);

    lv_obj_t *v = lv_label_create(card);
    lv_label_set_text(v, "--");
    lv_obj_set_style_text_color(v, UI_COLOR_TEXT, 0);
    lv_obj_align(v, LV_ALIGN_BOTTOM_LEFT, 2, -8);

    *out_val = v;
    return card;
}

static void build_page_stats(display_ui_t *ui) {
    lv_obj_t *tile = ui->tile_stats;
    lv_obj_set_style_pad_all(tile, 8, 0);
    lv_obj_clear_flag(tile, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *title = lv_label_create(tile);
    lv_label_set_text(title, UI_LABEL_TITLE_STATS);
    lv_obj_set_style_text_color(title, UI_COLOR_TEXT, 0);
    lv_obj_align(title, LV_ALIGN_TOP_LEFT, 2, 4);

    ui->stats_container = lv_obj_create(tile);
    lv_obj_set_size(ui->stats_container, 224, 210);
    lv_obj_align(ui->stats_container, LV_ALIGN_TOP_MID, 0, 34);
    lv_obj_set_style_bg_opa(ui->stats_container, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(ui->stats_container, 0, 0);
    lv_obj_set_style_pad_all(ui->stats_container, 0, 0);
    lv_obj_clear_flag(ui->stats_container, LV_OBJ_FLAG_SCROLLABLE);

    create_metric_tile(ui->stats_container, UI_LABEL_STAT_JOBS,      0,   0, &ui->val_total_jobs);
    create_metric_tile(ui->stats_container, UI_LABEL_STAT_CHARS,   116,   0, &ui->val_total_chars);
    create_metric_tile(ui->stats_container, UI_LABEL_STAT_AVG_SPEED, 0, 106, &ui->val_avg_speed);
    create_metric_tile(ui->stats_container, UI_LABEL_STAT_LAST_DUR, 116, 106, &ui->val_last_duration);
}

static void build_page_settings(display_ui_t *ui) {
    static const char *const k_mode_names[3] = {
        UI_LABEL_MODE_CONSERVATIVE,
        UI_LABEL_MODE_STANDARD,
        UI_LABEL_MODE_DEEP
    };
    lv_obj_t *tile = ui->tile_settings;
    uint8_t i;

    lv_obj_set_style_pad_all(tile, 8, 0);
    lv_obj_clear_flag(tile, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *hdr = lv_label_create(tile);
    lv_label_set_text(hdr, UI_LABEL_SECTION_MODE);
    lv_obj_set_style_text_color(hdr, UI_COLOR_TEXT, 0);
    lv_obj_align(hdr, LV_ALIGN_TOP_LEFT, 2, 2);

    ui->mode_hint_label = lv_label_create(tile);
    lv_label_set_text(ui->mode_hint_label, "");
    lv_obj_set_style_text_color(ui->mode_hint_label, UI_COLOR_GREEN, 0);
    lv_obj_align(ui->mode_hint_label, LV_ALIGN_TOP_RIGHT, -2, 2);
    lv_obj_add_flag(ui->mode_hint_label, LV_OBJ_FLAG_HIDDEN);

    ui->settings_container = lv_obj_create(tile);
    lv_obj_set_size(ui->settings_container, 224, 232);
    lv_obj_align(ui->settings_container, LV_ALIGN_TOP_MID, 0, 28);
    lv_obj_set_style_bg_opa(ui->settings_container, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(ui->settings_container, 0, 0);
    lv_obj_set_style_pad_all(ui->settings_container, 0, 0);
    lv_obj_clear_flag(ui->settings_container, LV_OBJ_FLAG_SCROLLABLE);

    for (i = 0u; i < 3u; i++) {
        lv_obj_t *btn = lv_btn_create(ui->settings_container);
        lv_obj_set_size(btn, 224, 38);
        lv_obj_set_pos(btn, 0, (lv_coord_t)(i * 44));
        lv_obj_set_style_bg_color(btn, UI_COLOR_CARD, 0);
        lv_obj_set_style_border_color(btn, UI_COLOR_BORDER, 0);
        lv_obj_set_style_border_width(btn, 1, 0);
        lv_obj_set_style_radius(btn, 8, 0);
        lv_obj_add_event_cb(btn, on_mode_btn_clicked, LV_EVENT_CLICKED, ui);

        lv_obj_t *lbl = lv_label_create(btn);
        lv_label_set_text(lbl, k_mode_names[i]);
        lv_obj_center(lbl);
        ui->mode_btns[i] = btn;
    }

    /* Connection info card */
    lv_obj_t *info_card = create_card(ui->settings_container, 224, 86);
    lv_obj_set_pos(info_card, 0, 140);

    lv_obj_t *k_tr = lv_label_create(info_card);
    lv_label_set_text(k_tr, UI_LABEL_TRANSPORT_KEY);
    lv_obj_set_style_text_color(k_tr, UI_COLOR_MUTED, 0);
    lv_obj_align(k_tr, LV_ALIGN_TOP_LEFT, 2, 4);

    ui->val_transport = lv_label_create(info_card);
    lv_label_set_text(ui->val_transport, "USB串口");
    lv_obj_set_style_text_color(ui->val_transport, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->val_transport, LV_ALIGN_TOP_RIGHT, -2, 4);

    lv_obj_t *k_ip = lv_label_create(info_card);
    lv_label_set_text(k_ip, UI_LABEL_NODE_IP_KEY);
    lv_obj_set_style_text_color(k_ip, UI_COLOR_MUTED, 0);
    lv_obj_align(k_ip, LV_ALIGN_BOTTOM_LEFT, 2, -4);

    ui->val_node_ip = lv_label_create(info_card);
    lv_label_set_text(ui->val_node_ip, "--");
    lv_obj_set_style_text_color(ui->val_node_ip, UI_COLOR_TEXT, 0);
    lv_obj_align(ui->val_node_ip, LV_ALIGN_BOTTOM_RIGHT, -2, -4);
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
    lv_obj_set_style_pad_all(nav, 4, 0);
    lv_obj_clear_flag(nav, LV_OBJ_FLAG_SCROLLABLE);

    for (i = 0u; i < 3u; i++) {
        lv_obj_t *btn = lv_btn_create(nav);
        lv_obj_set_size(btn, 74, 34);
        lv_obj_set_pos(btn, (lv_coord_t)(i * 78), 0);
        lv_obj_set_style_radius(btn, 6, 0);
        lv_obj_set_style_shadow_width(btn, 0, 0);
        lv_obj_add_event_cb(btn, on_nav_btn_clicked, LV_EVENT_CLICKED, ui);

        lv_obj_t *lbl = lv_label_create(btn);
        lv_label_set_text(lbl, k_nav_names[i]);
        lv_obj_center(lbl);
        ui->nav_btns[i] = btn;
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
    display_ui_apply_state(ui, &init_state);
}

void display_ui_apply_state(display_ui_t *ui, const display_state_t *state) {
    display_ui_viewmodel_t vm;
    char pct_buf[8];
    lv_opa_t content_opa;
    uint8_t i;

    if (ui == NULL || state == NULL) {
        return;
    }

    display_ui_build_viewmodel(state, &vm);
    ui->cur_pause_action = vm.pause_resume_action;
    content_opa = vm.offline_dimmed ? LV_OPA_50 : LV_OPA_COVER;

    /* Page 1: Link & engine status pills */
    lv_label_set_text(ui->link_label, vm.link_text);
    lv_obj_set_style_bg_color(ui->link_pill,
                              vm.link_online ? UI_COLOR_GREEN : UI_COLOR_OFFLINE, 0);

    lv_label_set_text(ui->engine_label, vm.engine_text);
    if (!vm.link_online) {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_OFFLINE, 0);
    } else if (vm.engine_state == DISPLAY_ENGINE_READY) {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_GREEN, 0);
    } else if (vm.engine_state == DISPLAY_ENGINE_LOADING) {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_AMBER, 0);
    } else if (vm.engine_state == DISPLAY_ENGINE_ERROR) {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_RED, 0);
    } else {
        lv_obj_set_style_bg_color(ui->engine_pill, UI_COLOR_OFFLINE, 0);
    }

    lv_label_set_text(ui->banner_label, vm.status_banner_text);
    if (vm.link_online && !vm.engine_ready) {
        lv_obj_set_style_text_color(ui->banner_label, UI_COLOR_AMBER, 0);
    } else if (vm.link_online) {
        lv_obj_set_style_text_color(ui->banner_label, UI_COLOR_GREEN, 0);
    } else {
        lv_obj_set_style_text_color(ui->banner_label, UI_COLOR_MUTED, 0);
    }

    /* Page 1: Task card (dimmed when offline while preserving last known values) */
    lv_obj_set_style_opa(ui->status_card, content_opa, 0);
    lv_label_set_text(ui->job_state_label, vm.job_state_text);
    lv_label_set_text(ui->job_mode_label, vm.job_mode_badge);
    lv_bar_set_value(ui->progress_bar, vm.progress_pct, LV_ANIM_OFF);
    lv_label_set_text(ui->segment_label, vm.segment_text);
    snprintf(pct_buf, sizeof(pct_buf), "%u%%", (unsigned int)vm.progress_pct);
    lv_label_set_text(ui->pct_label, pct_buf);
    lv_label_set_text(ui->queue_label, vm.queue_text);
    lv_label_set_text(ui->speed_label, vm.speed_text);

    lv_label_set_text(ui->btn_pause_resume_label, vm.pause_resume_text);
    set_btn_enabled(ui->btn_pause_resume, vm.pause_resume_enabled);
    set_btn_enabled(ui->btn_cancel, vm.cancel_enabled);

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
                                  selected ? UI_COLOR_BLUE : UI_COLOR_CARD, 0);
        lv_obj_set_style_border_color(ui->mode_btns[i],
                                      selected ? UI_COLOR_BLUE : UI_COLOR_BORDER, 0);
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
