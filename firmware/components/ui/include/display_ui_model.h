#ifndef DISPLAY_UI_MODEL_H
#define DISPLAY_UI_MODEL_H

#include "display_protocol.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Static UI labels shared by LVGL pages and Flash font coverage tests */
#define UI_LABEL_NAV_STATUS        "状态"
#define UI_LABEL_NAV_STATS         "统计"
#define UI_LABEL_NAV_SETTINGS      "设置"

#define UI_LABEL_TITLE_STATS       "历史统计"
#define UI_LABEL_STAT_JOBS         "累计任务"
#define UI_LABEL_STAT_CHARS        "累计字数"
#define UI_LABEL_STAT_AVG_SPEED    "平均速度"
#define UI_LABEL_STAT_LAST_DUR     "最近耗时"

#define UI_LABEL_TITLE_SETTINGS    "设置与模式"
#define UI_LABEL_SECTION_MODE      "默认改写模式"
#define UI_LABEL_SECTION_LINK      "连接信息"
#define UI_LABEL_TRANSPORT_KEY     "传输通道"
#define UI_LABEL_NODE_IP_KEY       "节点地址"
#define UI_LABEL_JOB_MODE_PREFIX   "任务模式"
#define UI_LABEL_SEG_PROGRESS      "分片进度"

#define UI_LABEL_MODE_CONSERVATIVE "保守润色"
#define UI_LABEL_MODE_STANDARD     "标准降AI"
#define UI_LABEL_MODE_DEEP         "深度改写"

typedef struct {
    /* Page 1: Main status page */
    bool link_online;
    bool engine_ready;
    bool offline_dimmed;
    display_engine_state_t engine_state;
    display_job_state_t job_state;

    char link_text[24];
    char engine_text[24];
    char status_banner_text[48];
    char job_mode_badge[24];
    char job_state_text[24];

    uint8_t progress_pct;
    char segment_text[24];
    char queue_text[24];
    char speed_text[32];

    char pause_resume_text[16];
    bool pause_resume_enabled;
    display_action_t pause_resume_action;

    char cancel_text[16];
    bool cancel_enabled;

    /* Page 2: History stats page */
    bool has_stats;
    char total_jobs_text[24];
    char total_chars_text[32];
    char avg_speed_text[32];
    char last_duration_text[24];

    /* Page 3: Settings & mode page */
    display_mode_t selected_mode;
    bool mode_buttons_enabled;
    bool mode_hint_visible;
    char mode_hint_text[32];
    char transport_text[32];
    char node_ip_text[DISPLAY_NODE_IP_MAX];
} display_ui_viewmodel_t;

/* Pure C presenter: transforms display_state_t into deterministic UTF-8 UI view-model */
void display_ui_build_viewmodel(const display_state_t *state, display_ui_viewmodel_t *out_vm);

/* Label helpers (fixed UI strings only; no dynamic user text per ADR-0003) */
const char *display_ui_mode_label(display_mode_t mode);
const char *display_ui_job_state_label(display_job_state_t state);
const char *display_ui_engine_state_label(display_engine_state_t state);

/* Exposes every static UI label for automated Flash font charset verification */
const char *const *display_ui_static_labels(size_t *out_count);

#ifdef __cplusplus
}
#endif

#endif /* DISPLAY_UI_MODEL_H */
