#include "display_protocol.h"
#include "display_ui_model.h"
#include "ui_font_zh_16.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

static int g_tests_run = 0;
static int g_tests_failed = 0;
static int g_current_failed = 0;

#define ASSERT_TRUE(cond)                                                              \
    do {                                                                               \
        if (!(cond)) {                                                                 \
            fprintf(stderr, "  FAIL %s:%d: expected true: %s\n", __FILE__, __LINE__, #cond); \
            g_current_failed = 1;                                                      \
            return;                                                                    \
        }                                                                              \
    } while (0)

#define ASSERT_FALSE(cond) ASSERT_TRUE(!(cond))

#define ASSERT_EQ_INT(expected, actual)                                                \
    do {                                                                               \
        int64_t _e = (int64_t)(expected);                                              \
        int64_t _a = (int64_t)(actual);                                                \
        if (_e != _a) {                                                                \
            fprintf(stderr, "  FAIL %s:%d: expected %" PRId64 ", got %" PRId64 " (%s)\n", \
                    __FILE__, __LINE__, _e, _a, #actual);                              \
            g_current_failed = 1;                                                      \
            return;                                                                    \
        }                                                                              \
    } while (0)

#define ASSERT_EQ_UINT(expected, actual)                                               \
    do {                                                                               \
        uint64_t _e = (uint64_t)(expected);                                            \
        uint64_t _a = (uint64_t)(actual);                                              \
        if (_e != _a) {                                                                \
            fprintf(stderr, "  FAIL %s:%d: expected %" PRIu64 ", got %" PRIu64 " (%s)\n", \
                    __FILE__, __LINE__, _e, _a, #actual);                              \
            g_current_failed = 1;                                                      \
            return;                                                                    \
        }                                                                              \
    } while (0)

#define ASSERT_EQ_STR(expected, actual)                                                \
    do {                                                                               \
        const char *_e = (expected);                                                   \
        const char *_a = (actual);                                                     \
        if (_e == NULL || _a == NULL || strcmp(_e, _a) != 0) {                         \
            fprintf(stderr, "  FAIL %s:%d: expected \"%s\", got \"%s\"\n",             \
                    __FILE__, __LINE__, _e ? _e : "(null)", _a ? _a : "(null)");       \
            g_current_failed = 1;                                                      \
            return;                                                                    \
        }                                                                              \
    } while (0)

#define RUN_TEST(fn)                                                                   \
    do {                                                                               \
        g_tests_run++;                                                                 \
        g_current_failed = 0;                                                          \
        fn();                                                                          \
        if (g_current_failed) {                                                        \
            g_tests_failed++;                                                          \
            fprintf(stderr, "[FAIL] %s\n", #fn);                                       \
        } else {                                                                       \
            printf("[PASS] %s\n", #fn);                                                \
        }                                                                              \
    } while (0)

/* Minimal UTF-8 decoder for verifying every glyph against ui_font_zh_16 */
static bool check_utf8_covered_by_font(const char *s) {
    const unsigned char *p = (const unsigned char *)s;
    if (s == NULL) {
        return true;
    }
    while (*p != '\0') {
        uint32_t cp = 0;
        if ((*p & 0x80u) == 0u) {
            cp = *p++;
        } else if ((*p & 0xE0u) == 0xC0u) {
            cp = ((uint32_t)(p[0] & 0x1Fu) << 6) | (uint32_t)(p[1] & 0x3Fu);
            p += 2;
        } else if ((*p & 0xF0u) == 0xE0u) {
            cp = ((uint32_t)(p[0] & 0x0Fu) << 12) |
                 ((uint32_t)(p[1] & 0x3Fu) << 6) |
                 (uint32_t)(p[2] & 0x3Fu);
            p += 3;
        } else if ((*p & 0xF8u) == 0xF0u) {
            cp = ((uint32_t)(p[0] & 0x07u) << 18) |
                 ((uint32_t)(p[1] & 0x3Fu) << 12) |
                 ((uint32_t)(p[2] & 0x3Fu) << 6) |
                 (uint32_t)(p[3] & 0x3Fu);
            p += 4;
        } else {
            return false;
        }
        if (cp == '\n' || cp == '\r') {
            continue;
        }
        if (!ui_font_zh_16_contains_codepoint(cp)) {
            fprintf(stderr, "  MISSING FONT GLYPH: U+%04" PRIX32 " in string \"%s\"\n", cp, s);
            return false;
        }
    }
    return true;
}

/* --------------------------------------------------------------------------
 * Test 1: Initial offline state -> grayed out & all controls disabled
 * -------------------------------------------------------------------------- */
static void test_ui_initial_offline_state(void) {
    display_state_t st;
    display_ui_viewmodel_t vm;

    display_state_init(&st);
    display_ui_build_viewmodel(&st, &vm);

    ASSERT_FALSE(vm.link_online);
    ASSERT_TRUE(vm.offline_dimmed);
    ASSERT_EQ_STR("已离线", vm.link_text);
    ASSERT_EQ_STR("--", vm.engine_text);
    ASSERT_EQ_STR("已离线 · 保留末次状态", vm.status_banner_text);
    ASSERT_EQ_STR("空闲", vm.job_mode_badge);
    ASSERT_EQ_STR("空闲", vm.job_state_text);
    ASSERT_EQ_STR("0/0", vm.segment_text);
    ASSERT_EQ_STR("排队 0", vm.queue_text);
    ASSERT_EQ_STR("≈ 0.0 tok/s", vm.speed_text);
    ASSERT_FALSE(vm.pause_resume_enabled);
    ASSERT_FALSE(vm.cancel_enabled);
    ASSERT_FALSE(vm.mode_buttons_enabled);
    ASSERT_EQ_STR("--", vm.total_jobs_text);
    ASSERT_EQ_STR("--", vm.total_chars_text);
    ASSERT_EQ_STR("--", vm.avg_speed_text);
    ASSERT_EQ_STR("--", vm.last_duration_text);
    ASSERT_EQ_STR("--", vm.node_ip_text);
}

/* --------------------------------------------------------------------------
 * Test 2: Link online + engine loading/error shows "已连接 · 引擎未就绪"
 * -------------------------------------------------------------------------- */
static void test_ui_link_online_engine_not_ready(void) {
    display_protocol_rx_t rx;
    display_state_t st;
    display_ui_viewmodel_t vm;
    const char *hb_loading =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"loading\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n";
    const char *hb_error =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"error\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"conservative\"}\n";

    display_protocol_rx_init(&rx);
    display_state_init(&st);

    display_protocol_rx_feed(&rx, &st, (const uint8_t *)hb_loading, strlen(hb_loading), 1000u);
    display_ui_build_viewmodel(&st, &vm);
    ASSERT_TRUE(vm.link_online);
    ASSERT_FALSE(vm.engine_ready);
    ASSERT_FALSE(vm.offline_dimmed);
    ASSERT_EQ_STR("USB已连接", vm.link_text);
    ASSERT_EQ_STR("加载中", vm.engine_text);
    ASSERT_EQ_STR("已连接 · 引擎未就绪", vm.status_banner_text);
    ASSERT_EQ_STR("USB串口", vm.transport_text);
    ASSERT_EQ_STR("192.168.1.50", vm.node_ip_text);
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, vm.selected_mode);
    ASSERT_TRUE(vm.mode_buttons_enabled);

    display_protocol_rx_feed(&rx, &st, (const uint8_t *)hb_error, strlen(hb_error), 2000u);
    display_ui_build_viewmodel(&st, &vm);
    ASSERT_TRUE(vm.link_online);
    ASSERT_FALSE(vm.engine_ready);
    ASSERT_EQ_STR("USB已连接", vm.link_text);
    ASSERT_EQ_STR("引擎异常", vm.engine_text);
    ASSERT_EQ_STR("已连接 · 引擎未就绪", vm.status_banner_text);
    ASSERT_EQ_INT(DISPLAY_MODE_CONSERVATIVE, vm.selected_mode);
}

/* --------------------------------------------------------------------------
 * Test 3: Running/Paused job + stats + mode switch ACK + offline retention
 * -------------------------------------------------------------------------- */
static void test_ui_running_paused_stats_mode_and_offline_retention(void) {
    display_protocol_rx_t rx;
    display_state_t st;
    display_ui_viewmodel_t vm;
    char cmd_buf[DISPLAY_TX_FRAME_MAX + 1u];
    size_t cmd_len = 0;
    uint32_t cmd_id = 0;

    const char *hb_ready =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n";
    const char *js_running =
        "{\"v\":1,\"type\":\"job_state\",\"state\":\"running\",\"queue_len\":1,"
        "\"seg_done\":2,\"seg_total\":5,\"progress_pct\":40,\"tok_per_sec_est\":11.4,"
        "\"job_mode\":\"standard\",\"default_mode\":\"standard\"}\n";
    const char *stats =
        "{\"v\":1,\"type\":\"stats\",\"total_jobs\":12,\"total_chars\":18420,"
        "\"avg_tok_per_sec\":10.8,\"last_duration_s\":24.5}\n";
    const char *ack_mode_ok =
        "{\"v\":1,\"type\":\"ack\",\"cmd_id\":1,\"ok\":true,"
        "\"state\":\"paused\",\"job_mode\":\"standard\",\"default_mode\":\"deep\"}\n";

    display_protocol_rx_init(&rx);
    display_state_init(&st);

    display_protocol_rx_feed(&rx, &st, (const uint8_t *)hb_ready, strlen(hb_ready), 1000u);
    display_protocol_rx_feed(&rx, &st, (const uint8_t *)js_running, strlen(js_running), 1100u);
    display_protocol_rx_feed(&rx, &st, (const uint8_t *)stats, strlen(stats), 1200u);

    display_ui_build_viewmodel(&st, &vm);
    ASSERT_TRUE(vm.link_online);
    ASSERT_TRUE(vm.engine_ready);
    ASSERT_EQ_STR("引擎就绪", vm.engine_text);
    ASSERT_EQ_STR("已连接 · 引擎就绪", vm.status_banner_text);
    ASSERT_EQ_STR("标准降AI", vm.job_mode_badge);
    ASSERT_EQ_STR("改写中", vm.job_state_text);
    ASSERT_EQ_UINT(40u, vm.progress_pct);
    ASSERT_EQ_STR("2/5", vm.segment_text);
    ASSERT_EQ_STR("排队 1", vm.queue_text);
    ASSERT_EQ_STR("≈ 11.4 tok/s", vm.speed_text);
    ASSERT_TRUE(vm.pause_resume_enabled);
    ASSERT_EQ_STR("暂停", vm.pause_resume_text);
    ASSERT_EQ_INT(DISPLAY_ACTION_PAUSE, vm.pause_resume_action);
    ASSERT_TRUE(vm.cancel_enabled);

    /* Page 2 stats */
    ASSERT_TRUE(vm.has_stats);
    ASSERT_EQ_STR("12 次", vm.total_jobs_text);
    ASSERT_EQ_STR("18420 字", vm.total_chars_text);
    ASSERT_EQ_STR("10.8 tok/s", vm.avg_speed_text);
    ASSERT_EQ_STR("24.5 s", vm.last_duration_text);

    /* Page 3 set_mode -> pending -> ACK confirmed ("新任务生效") */
    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&st, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_DEEP,
                                           cmd_buf, sizeof(cmd_buf), &cmd_len, &cmd_id));
    display_ui_build_viewmodel(&st, &vm);
    ASSERT_TRUE(vm.mode_hint_visible);
    ASSERT_EQ_STR("切换中...", vm.mode_hint_text);

    display_protocol_rx_feed(&rx, &st, (const uint8_t *)ack_mode_ok, strlen(ack_mode_ok), 1500u);
    display_ui_build_viewmodel(&st, &vm);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, vm.selected_mode);
    ASSERT_EQ_STR("标准降AI", vm.job_mode_badge); /* locked job_mode unchanged */
    ASSERT_TRUE(vm.mode_hint_visible);
    ASSERT_EQ_STR("新任务生效", vm.mode_hint_text);
    ASSERT_EQ_STR("已暂停", vm.job_state_text);
    ASSERT_EQ_STR("继续", vm.pause_resume_text);
    ASSERT_EQ_INT(DISPLAY_ACTION_RESUME, vm.pause_resume_action);

    /* Transition offline after 6s -> retains last known values, dims UI, disables buttons */
    ASSERT_TRUE(display_state_tick(&st, 7500u));
    display_ui_build_viewmodel(&st, &vm);
    ASSERT_FALSE(vm.link_online);
    ASSERT_TRUE(vm.offline_dimmed);
    ASSERT_EQ_STR("已离线", vm.link_text);
    ASSERT_EQ_STR("2/5", vm.segment_text);
    ASSERT_EQ_STR("≈ 11.4 tok/s", vm.speed_text);
    ASSERT_EQ_STR("12 次", vm.total_jobs_text);
    ASSERT_FALSE(vm.pause_resume_enabled);
    ASSERT_FALSE(vm.cancel_enabled);
    ASSERT_FALSE(vm.mode_buttons_enabled);
}

/* --------------------------------------------------------------------------
 * Test 4: Flash font covers 100% of static UI labels & all viewmodel strings
 * -------------------------------------------------------------------------- */
static void test_flash_font_covers_entire_ui_charset(void) {
    size_t static_count = 0;
    const char *const *static_labels = display_ui_static_labels(&static_count);
    size_t i;
    int e, js, m, ms;

    ASSERT_TRUE(ui_font_zh_16_glyph_count() >= 150u);
    ASSERT_TRUE(static_labels != NULL && static_count > 0u);

    for (i = 0; i < static_count; i++) {
        ASSERT_TRUE(check_utf8_covered_by_font(static_labels[i]));
    }

    /* Exhaustively check every enum combination in display_ui_build_viewmodel */
    for (e = DISPLAY_ENGINE_UNKNOWN; e <= DISPLAY_ENGINE_ERROR; e++) {
        for (js = DISPLAY_JOB_IDLE; js <= DISPLAY_JOB_FAILED; js++) {
            for (m = DISPLAY_MODE_NONE; m <= DISPLAY_MODE_DEEP; m++) {
                for (ms = DISPLAY_MODE_SWITCH_IDLE; ms <= DISPLAY_MODE_SWITCH_REJECTED; ms++) {
                    display_state_t st;
                    display_ui_viewmodel_t vm;
                    display_state_init(&st);
                    st.link_online = (ms % 2 == 0);
                    st.engine_state = (display_engine_state_t)e;
                    st.job_state = (display_job_state_t)js;
                    st.job_mode = (display_mode_t)m;
                    st.default_mode = (display_mode_t)m;
                    st.seg_done = 3u;
                    st.seg_total = 10u;
                    st.progress_pct = 30u;
                    st.queue_len = 2u;
                    st.tok_per_sec_est = 12.8f;
                    st.has_stats = true;
                    st.total_jobs = 99u;
                    st.total_chars = 123456u;
                    st.avg_tok_per_sec = 11.5f;
                    st.last_duration_s = 34.5f;
                    st.mode_switch_status = (display_mode_switch_status_t)ms;
                    st.next_job_effective_hint = (ms == DISPLAY_MODE_SWITCH_CONFIRMED);
                    snprintf(st.transport, sizeof(st.transport), "%s",
                             (e % 2 == 0) ? "usb_serial" : "wifi");
                    snprintf(st.node_ip, sizeof(st.node_ip), "192.168.1.50");

                    display_ui_build_viewmodel(&st, &vm);
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.link_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.engine_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.status_banner_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.job_mode_badge));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.job_state_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.segment_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.queue_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.speed_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.pause_resume_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.cancel_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.total_jobs_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.total_chars_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.avg_speed_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.last_duration_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.mode_hint_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.transport_text));
                    ASSERT_TRUE(check_utf8_covered_by_font(vm.node_ip_text));
                }
            }
        }
    }
}

int main(void) {
    printf("=== UI ViewModel & Flash Font Host Tests ===\n");
    RUN_TEST(test_ui_initial_offline_state);
    RUN_TEST(test_ui_link_online_engine_not_ready);
    RUN_TEST(test_ui_running_paused_stats_mode_and_offline_retention);
    RUN_TEST(test_flash_font_covers_entire_ui_charset);

    printf("\nSummary: %d/%d passed\n", g_tests_run - g_tests_failed, g_tests_run);
    return (g_tests_failed == 0) ? 0 : 1;
}
