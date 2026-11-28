#include "display_ui_model.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

static const char *const s_static_labels[] = {
    UI_LABEL_NAV_STATUS,
    UI_LABEL_NAV_STATS,
    UI_LABEL_NAV_SETTINGS,
    UI_LABEL_TITLE_STATS,
    UI_LABEL_STAT_JOBS,
    UI_LABEL_STAT_CHARS,
    UI_LABEL_STAT_AVG_SPEED,
    UI_LABEL_STAT_LAST_DUR,
    UI_LABEL_TITLE_SETTINGS,
    UI_LABEL_SECTION_MODE,
    UI_LABEL_SECTION_LINK,
    UI_LABEL_TRANSPORT_KEY,
    UI_LABEL_NODE_IP_KEY,
    UI_LABEL_JOB_MODE_PREFIX,
    UI_LABEL_SEG_PROGRESS,
    UI_LABEL_MODE_CONSERVATIVE,
    UI_LABEL_MODE_STANDARD,
    UI_LABEL_MODE_DEEP
};

const char *const *display_ui_static_labels(size_t *out_count) {
    if (out_count != NULL) {
        *out_count = sizeof(s_static_labels) / sizeof(s_static_labels[0]);
    }
    return s_static_labels;
}

const char *display_ui_mode_label(display_mode_t mode) {
    switch (mode) {
    case DISPLAY_MODE_CONSERVATIVE: return UI_LABEL_MODE_CONSERVATIVE;
    case DISPLAY_MODE_STANDARD:     return UI_LABEL_MODE_STANDARD;
    case DISPLAY_MODE_DEEP:         return UI_LABEL_MODE_DEEP;
    case DISPLAY_MODE_NONE:
    default:                        return "空闲";
    }
}

const char *display_ui_job_state_label(display_job_state_t state) {
    switch (state) {
    case DISPLAY_JOB_IDLE:      return "空闲";
    case DISPLAY_JOB_QUEUED:    return "排队中";
    case DISPLAY_JOB_RUNNING:   return "改写中";
    case DISPLAY_JOB_PAUSING:   return "暂停中";
    case DISPLAY_JOB_PAUSED:    return "已暂停";
    case DISPLAY_JOB_COMPLETED: return "已完成";
    case DISPLAY_JOB_CANCELLED: return "已取消";
    case DISPLAY_JOB_FAILED:    return "改写失败";
    default:                    return "空闲";
    }
}

const char *display_ui_engine_state_label(display_engine_state_t state) {
    switch (state) {
    case DISPLAY_ENGINE_READY:   return "引擎就绪";
    case DISPLAY_ENGINE_LOADING: return "加载中";
    case DISPLAY_ENGINE_ERROR:   return "引擎异常";
    case DISPLAY_ENGINE_UNKNOWN:
    default:                     return "--";
    }
}

static const char *format_transport_label(const char *transport) {
    if (transport == NULL || transport[0] == '\0') {
        return "USB串口";
    }
    if (strcmp(transport, "usb_serial") == 0) {
        return "USB串口";
    }
    if (strcmp(transport, "wifi") == 0) {
        return "Wi-Fi";
    }
    return transport;
}

void display_ui_build_viewmodel(const display_state_t *state, display_ui_viewmodel_t *out_vm) {
    if (out_vm == NULL) {
        return;
    }
    memset(out_vm, 0, sizeof(*out_vm));
    if (state == NULL) {
        return;
    }

    /* Link & engine status (strictly separated per spec Sec 12 & display-jsonl-v1.md) */
    out_vm->link_online = state->link_online;
    out_vm->engine_state = state->engine_state;
    out_vm->engine_ready = (state->engine_state == DISPLAY_ENGINE_READY);
    out_vm->offline_dimmed = !state->link_online;
    out_vm->job_state = state->job_state;

    snprintf(out_vm->link_text, sizeof(out_vm->link_text), "%s",
             state->link_online ? "USB已连接" : "已离线");

    if (state->link_online && state->engine_state == DISPLAY_ENGINE_UNKNOWN) {
        snprintf(out_vm->engine_text, sizeof(out_vm->engine_text), "检测中");
    } else {
        snprintf(out_vm->engine_text, sizeof(out_vm->engine_text), "%s",
                 display_ui_engine_state_label(state->engine_state));
    }

    if (!state->link_online) {
        snprintf(out_vm->status_banner_text, sizeof(out_vm->status_banner_text),
                 "已离线 · 保留末次状态");
    } else if (state->engine_state == DISPLAY_ENGINE_READY) {
        snprintf(out_vm->status_banner_text, sizeof(out_vm->status_banner_text),
                 "已连接 · 引擎就绪");
    } else {
        snprintf(out_vm->status_banner_text, sizeof(out_vm->status_banner_text),
                 "已连接 · 引擎未就绪");
    }

    /* Page 1: Job progress, locked job_mode badge, queue & speed */
    snprintf(out_vm->job_mode_badge, sizeof(out_vm->job_mode_badge), "%s",
             display_ui_mode_label(state->job_mode));
    snprintf(out_vm->job_state_text, sizeof(out_vm->job_state_text), "%s",
             display_ui_job_state_label(state->job_state));

    out_vm->progress_pct = (state->progress_pct <= 100u) ? state->progress_pct : 100u;
    snprintf(out_vm->segment_text, sizeof(out_vm->segment_text),
             "%" PRIu32 "/%" PRIu32, state->seg_done, state->seg_total);
    snprintf(out_vm->queue_text, sizeof(out_vm->queue_text),
             "排队 %" PRIu32, state->queue_len);
    snprintf(out_vm->speed_text, sizeof(out_vm->speed_text),
             "≈ %.1f tok/s", (double)state->tok_per_sec_est);

    /* Controls: pause/resume & cancel */
    out_vm->pause_resume_enabled = state->controls.pause_resume_enabled;
    if (state->controls.pause_resume_is_resume) {
        snprintf(out_vm->pause_resume_text, sizeof(out_vm->pause_resume_text), "继续");
        out_vm->pause_resume_action = DISPLAY_ACTION_RESUME;
    } else {
        snprintf(out_vm->pause_resume_text, sizeof(out_vm->pause_resume_text), "暂停");
        out_vm->pause_resume_action = DISPLAY_ACTION_PAUSE;
    }
    snprintf(out_vm->cancel_text, sizeof(out_vm->cancel_text), "取消");
    out_vm->cancel_enabled = state->controls.can_cancel;

    /* Page 2: History statistics */
    out_vm->has_stats = state->has_stats;
    if (state->has_stats) {
        snprintf(out_vm->total_jobs_text, sizeof(out_vm->total_jobs_text),
                 "%" PRIu32 " 次", state->total_jobs);
        snprintf(out_vm->total_chars_text, sizeof(out_vm->total_chars_text),
                 "%" PRIu64 " 字", state->total_chars);
        snprintf(out_vm->avg_speed_text, sizeof(out_vm->avg_speed_text),
                 "%.1f tok/s", (double)state->avg_tok_per_sec);
        snprintf(out_vm->last_duration_text, sizeof(out_vm->last_duration_text),
                 "%.1f s", (double)state->last_duration_s);
    } else {
        snprintf(out_vm->total_jobs_text, sizeof(out_vm->total_jobs_text), "--");
        snprintf(out_vm->total_chars_text, sizeof(out_vm->total_chars_text), "--");
        snprintf(out_vm->avg_speed_text, sizeof(out_vm->avg_speed_text), "--");
        snprintf(out_vm->last_duration_text, sizeof(out_vm->last_duration_text), "--");
    }

    /* Page 3: Settings & default mode */
    out_vm->selected_mode = state->default_mode;
    out_vm->mode_buttons_enabled = state->controls.can_set_mode;

    if (state->next_job_effective_hint ||
        state->mode_switch_status == DISPLAY_MODE_SWITCH_CONFIRMED) {
        out_vm->mode_hint_visible = true;
        snprintf(out_vm->mode_hint_text, sizeof(out_vm->mode_hint_text), "新任务生效");
    } else if (state->mode_switch_status == DISPLAY_MODE_SWITCH_PENDING) {
        out_vm->mode_hint_visible = true;
        snprintf(out_vm->mode_hint_text, sizeof(out_vm->mode_hint_text), "切换中...");
    } else if (state->mode_switch_status == DISPLAY_MODE_SWITCH_REJECTED) {
        out_vm->mode_hint_visible = true;
        snprintf(out_vm->mode_hint_text, sizeof(out_vm->mode_hint_text), "切换失败");
    } else {
        out_vm->mode_hint_visible = false;
        out_vm->mode_hint_text[0] = '\0';
    }

    snprintf(out_vm->transport_text, sizeof(out_vm->transport_text), "%s",
             format_transport_label(state->transport));
    if (state->node_ip[0] != '\0') {
        snprintf(out_vm->node_ip_text, sizeof(out_vm->node_ip_text), "%s", state->node_ip);
    } else {
        snprintf(out_vm->node_ip_text, sizeof(out_vm->node_ip_text), "--");
    }
}
