#ifndef DISPLAY_UI_H
#define DISPLAY_UI_H

#include "display_protocol.h"
#include "display_ui_model.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef void (*display_ui_cmd_cb_t)(display_action_t action,
                                    display_mode_t mode,
                                    void *user_ctx);

#if defined(ESP_PLATFORM) || defined(LV_LVGL_H_INCLUDE_SIMPLE)

#include "lvgl.h"

typedef struct {
    display_ui_cmd_cb_t on_cmd;
    void *user_ctx;
    display_action_t cur_pause_action;

    /* Root layout: 3-page swipeable tileview + bottom indicator nav bar */
    lv_obj_t *tileview;
    lv_obj_t *tile_status;
    lv_obj_t *tile_stats;
    lv_obj_t *tile_settings;
    lv_obj_t *nav_btns[3];
    lv_obj_t *nav_labels[3];
    lv_obj_t *nav_indicators[3];
    uint8_t active_page;

    /* Page 1: Main status widgets */
    lv_obj_t *link_dot;
    lv_obj_t *link_label;
    lv_obj_t *engine_pill;
    lv_obj_t *engine_label;

    lv_obj_t *status_card;
    lv_obj_t *state_dot;
    lv_obj_t *job_state_label;
    lv_obj_t *job_mode_pill;
    lv_obj_t *job_mode_label;

    /* P1-1 / P1-2: Event-driven 8-state geometric desktop pet */
    lv_obj_t *pet_face;
    lv_obj_t *pet_eye_l;
    lv_obj_t *pet_eye_r;
    lv_obj_t *pet_accent_bar;
    lv_obj_t *pet_doc_badge;
    lv_timer_t *pet_timer;
    uint32_t pet_tick;
    uint8_t pet_mood;
    uint8_t pet_poke_ticks;
    uint8_t pet_catch_ticks;
    display_job_state_t prev_job_state;

    lv_obj_t *progress_bar;
    lv_obj_t *segment_label;
    lv_obj_t *pct_label;
    lv_obj_t *queue_label;
    lv_obj_t *speed_label;

    lv_obj_t *btn_pause_resume;
    lv_obj_t *btn_pause_resume_label;
    lv_obj_t *btn_cancel;
    lv_obj_t *btn_cancel_label;

    /* Page 2: History stats widgets */
    lv_obj_t *stats_container;
    lv_obj_t *val_total_jobs;
    lv_obj_t *val_total_chars;
    lv_obj_t *val_avg_speed;
    lv_obj_t *val_last_duration;

    /* Page 3: Settings & mode widgets */
    lv_obj_t *settings_container;
    lv_obj_t *mode_btns[3];
    lv_obj_t *mode_labels[3];
    lv_obj_t *mode_radios[3];
    lv_obj_t *mode_hint_label;
    lv_obj_t *val_transport;
    lv_obj_t *val_node_ip;
} display_ui_t;

void display_ui_init(display_ui_t *ui, display_ui_cmd_cb_t on_cmd, void *user_ctx);
void display_ui_apply_state(display_ui_t *ui, const display_state_t *state);

#endif /* ESP_PLATFORM || LV_LVGL_H_INCLUDE_SIMPLE */

#ifdef __cplusplus
}
#endif

#endif /* DISPLAY_UI_H */
