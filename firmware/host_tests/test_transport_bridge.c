#include "display_bridge.h"
#include "display_protocol.h"
#include "display_transport.h"

#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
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

#define ASSERT_NEAR(expected, actual, eps)                                             \
    do {                                                                               \
        double _e = (double)(expected);                                                \
        double _a = (double)(actual);                                                  \
        if (fabs(_e - _a) > (double)(eps)) {                                           \
            fprintf(stderr, "  FAIL %s:%d: expected %.4f +/- %.4f, got %.4f\n",        \
                    __FILE__, __LINE__, _e, (double)(eps), _a);                        \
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

/* --------------------------------------------------------------------------
 * Test 1: Loopback transport open/close, ring-buffer wraparound, chunked read
 * -------------------------------------------------------------------------- */
static void test_loopback_transport_ring_and_errors(void) {
    display_transport_t t;
    display_loopback_ctx_t ctx;
    uint8_t payload[1500];
    uint8_t out[1500];
    size_t i;
    int rc;

    display_transport_loopback_init(&t, &ctx);
    ASSERT_EQ_STR("loopback", display_transport_name(&t));

    /* Operations before open fail cleanly */
    ASSERT_TRUE(display_transport_read(&t, out, 16u, 0u) < 0);
    ASSERT_TRUE(display_transport_write(&t, (const uint8_t *)"hi", 2u, 0u) < 0);

    ASSERT_EQ_INT(0, display_transport_open(&t));

    /* Write and pop from TX ring */
    for (i = 0; i < sizeof(payload); i++) {
        payload[i] = (uint8_t)(i & 0xFFu);
    }
    rc = display_transport_write(&t, payload, 1200u, 10u);
    ASSERT_EQ_INT(1200, rc);
    ASSERT_EQ_UINT(1200u, display_loopback_tx_available(&ctx));
    ASSERT_EQ_UINT(1200u, display_loopback_pop_tx(&ctx, out, sizeof(out)));
    ASSERT_EQ_INT(0, memcmp(payload, out, 1200u));
    ASSERT_EQ_UINT(0u, display_loopback_tx_available(&ctx));

    /* Wraparound write (1500 bytes after 1200 consumed on 2048-byte ring) */
    rc = display_transport_write(&t, payload, 1500u, 10u);
    ASSERT_EQ_INT(1500, rc);
    ASSERT_EQ_UINT(1500u, display_loopback_pop_tx(&ctx, out, sizeof(out)));
    ASSERT_EQ_INT(0, memcmp(payload, out, 1500u));

    /* RX chunk limiting simulates partial UART reads */
    ctx.max_read_chunk = 7u;
    ASSERT_EQ_UINT(20u, display_loopback_push_rx(&ctx, (const uint8_t *)"0123456789abcdefghij", 20u));
    rc = display_transport_read(&t, out, 64u, 0u);
    ASSERT_EQ_INT(7, rc);
    ASSERT_EQ_INT(0, memcmp(out, "0123456", 7u));
    rc = display_transport_read(&t, out, 64u, 0u);
    ASSERT_EQ_INT(7, rc);
    ASSERT_EQ_INT(0, memcmp(out, "789abcd", 7u));
    rc = display_transport_read(&t, out, 64u, 0u);
    ASSERT_EQ_INT(6, rc);
    ASSERT_EQ_INT(0, memcmp(out, "efghij", 6u));
    ASSERT_EQ_INT(0, display_transport_read(&t, out, 64u, 0u));

    /* Forced read/write errors */
    ctx.force_read_error = true;
    ASSERT_TRUE(display_transport_read(&t, out, 16u, 0u) < 0);
    ctx.force_read_error = false;

    ctx.force_write_error = true;
    ASSERT_TRUE(display_transport_write(&t, (const uint8_t *)"x", 1u, 0u) < 0);
    ctx.force_write_error = false;

    display_transport_close(&t);
    ASSERT_TRUE(display_transport_read(&t, out, 16u, 0u) < 0);
}

/* --------------------------------------------------------------------------
 * Test 2: Bridge 2s ping cadence, noisy RX filtering & snapshot ingestion
 * -------------------------------------------------------------------------- */
static void test_bridge_ping_cadence_and_noisy_rx(void) {
    display_transport_t t;
    display_loopback_ctx_t ctx;
    display_bridge_t bridge;
    char tx_buf[512];
    size_t tx_n;
    display_frame_t frame;
    const char *noisy_and_snapshot =
        "ESP-ROM:esp32c3-api1-20210207\n"
        "rst:0x1 (POWERON),boot:0xc (SPI_FAST_FLASH_BOOT)\n"
        "{\"v\":2,\"type\":\"heartbeat\",\"engine_state\":\"ready\",\"transport\":\"usb_serial\",\"node_ip\":\"1.2.3.4\",\"default_mode\":\"standard\"}\n"
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"loading\",\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n"
        "{\"v\":1,\"type\":\"job_state\",\"state\":\"running\",\"queue_len\":1,\"seg_done\":2,\"seg_total\":5,\"progress_pct\":40,\"tok_per_sec_est\":11.4,\"job_mode\":\"standard\",\"default_mode\":\"deep\"}\n"
        "{\"v\":1,\"type\":\"stats\",\"total_jobs\":12,\"total_chars\":18420,\"avg_tok_per_sec\":10.8,\"last_duration_s\":24.5}\n";

    display_transport_loopback_init(&t, &ctx);
    ctx.max_read_chunk = 19u; /* force multi-chunk draining inside bridge_step */

    display_bridge_init(&bridge, &t, "0.1.0");
    ASSERT_EQ_INT(0, display_bridge_open(&bridge));

    /* Step at t=0 -> immediately emits first ping */
    ASSERT_FALSE(display_bridge_step(&bridge, 0u, 0u));
    ASSERT_EQ_UINT(1u, bridge.tx_ping_count);
    tx_n = display_loopback_pop_tx(&ctx, (uint8_t *)tx_buf, sizeof(tx_buf) - 1u);
    tx_buf[tx_n] = '\0';
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"ping\",\"fw\":\"0.1.0\"}\n", tx_buf);
    ASSERT_EQ_INT(DISPLAY_PARSE_OK, display_parse_line(tx_buf, tx_n, &frame));

    /* At t=1999ms -> no second ping yet */
    ASSERT_FALSE(display_bridge_step(&bridge, 1999u, 0u));
    ASSERT_EQ_UINT(1u, bridge.tx_ping_count);
    ASSERT_EQ_UINT(0u, display_loopback_tx_available(&ctx));

    /* At t=2000ms -> emits second ping */
    ASSERT_FALSE(display_bridge_step(&bridge, 2000u, 0u));
    ASSERT_EQ_UINT(2u, bridge.tx_ping_count);
    tx_n = display_loopback_pop_tx(&ctx, (uint8_t *)tx_buf, sizeof(tx_buf) - 1u);
    tx_buf[tx_n] = '\0';
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"ping\",\"fw\":\"0.1.0\"}\n", tx_buf);

    /* Inject noisy boot lines + valid snapshot frames */
    ASSERT_EQ_UINT(strlen(noisy_and_snapshot),
                   display_loopback_push_rx(&ctx,
                                            (const uint8_t *)noisy_and_snapshot,
                                            strlen(noisy_and_snapshot)));
    ASSERT_TRUE(display_bridge_step(&bridge, 2500u, 0u));

    /* Verify link online + engine loading (strictly separated!) + job_state + stats */
    ASSERT_TRUE(bridge.state.link_online);
    ASSERT_EQ_INT(DISPLAY_ENGINE_LOADING, bridge.state.engine_state);
    ASSERT_EQ_INT(DISPLAY_HEADER_ONLINE_ENGINE_NOT_READY, bridge.state.header_status);
    ASSERT_EQ_STR("usb_serial", bridge.state.transport);
    ASSERT_EQ_STR("192.168.1.50", bridge.state.node_ip);
    ASSERT_EQ_INT(DISPLAY_JOB_RUNNING, bridge.state.job_state);
    ASSERT_EQ_UINT(2u, bridge.state.seg_done);
    ASSERT_EQ_UINT(5u, bridge.state.seg_total);
    ASSERT_EQ_UINT(40u, bridge.state.progress_pct);
    ASSERT_NEAR(11.4, bridge.state.tok_per_sec_est, 0.01);
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, bridge.state.job_mode);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, bridge.state.default_mode);
    ASSERT_TRUE(bridge.state.has_stats);
    ASSERT_EQ_UINT(12u, bridge.state.total_jobs);
    ASSERT_EQ_UINT(18420u, bridge.state.total_chars);
    ASSERT_EQ_UINT(3u, bridge.rx.accepted_frames);
    ASSERT_EQ_UINT(3u, bridge.rx.rejected_frames);

    display_bridge_close(&bridge);
}

/* --------------------------------------------------------------------------
 * Test 3: Bridge touch commands, offline guard, cmd_id increment & ACK match
 * -------------------------------------------------------------------------- */
static void test_bridge_commands_ack_and_offline_timeout(void) {
    display_transport_t t;
    display_loopback_ctx_t ctx;
    display_bridge_t bridge;
    char tx_buf[512];
    size_t tx_n;
    uint32_t cmd_id = 0;

    const char *hb_ready =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n";
    const char *js_running =
        "{\"v\":1,\"type\":\"job_state\",\"state\":\"running\",\"queue_len\":0,"
        "\"seg_done\":1,\"seg_total\":4,\"progress_pct\":25,\"tok_per_sec_est\":10.2,"
        "\"job_mode\":\"standard\",\"default_mode\":\"standard\"}\n";
    const char *ack_pause =
        "{\"v\":1,\"type\":\"ack\",\"cmd_id\":1,\"ok\":true,"
        "\"state\":\"pausing\",\"job_mode\":\"standard\",\"default_mode\":\"standard\"}\n";
    const char *ack_mode =
        "{\"v\":1,\"type\":\"ack\",\"cmd_id\":2,\"ok\":true,"
        "\"state\":\"pausing\",\"job_mode\":\"standard\",\"default_mode\":\"deep\"}\n";

    display_transport_loopback_init(&t, &ctx);
    display_bridge_init(&bridge, &t, "0.1.0");
    ASSERT_EQ_INT(0, display_bridge_open(&bridge));

    /* Cannot send commands while offline */
    ASSERT_EQ_INT(DISPLAY_BRIDGE_ERR_OFFLINE,
                  display_bridge_send_cmd(&bridge, DISPLAY_ACTION_PAUSE, DISPLAY_MODE_NONE, &cmd_id));
    ASSERT_EQ_UINT(0u, display_loopback_tx_available(&ctx));

    /* Bring link online */
    display_loopback_push_rx(&ctx, (const uint8_t *)hb_ready, strlen(hb_ready));
    display_loopback_push_rx(&ctx, (const uint8_t *)js_running, strlen(js_running));
    ASSERT_TRUE(display_bridge_step(&bridge, 1000u, 0u));
    /* Drain initial ping */
    display_loopback_pop_tx(&ctx, (uint8_t *)tx_buf, sizeof(tx_buf));

    /* Send pause command -> cmd_id=1 written to transport TX */
    ASSERT_EQ_INT(DISPLAY_BRIDGE_OK,
                  display_bridge_send_cmd(&bridge, DISPLAY_ACTION_PAUSE, DISPLAY_MODE_NONE, &cmd_id));
    ASSERT_EQ_UINT(1u, cmd_id);
    ASSERT_EQ_UINT(1u, bridge.tx_cmd_count);
    tx_n = display_loopback_pop_tx(&ctx, (uint8_t *)tx_buf, sizeof(tx_buf) - 1u);
    tx_buf[tx_n] = '\0';
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"cmd\",\"cmd_id\":1,\"action\":\"pause\"}\n", tx_buf);

    /* Receive pause ACK */
    display_loopback_push_rx(&ctx, (const uint8_t *)ack_pause, strlen(ack_pause));
    ASSERT_TRUE(display_bridge_step(&bridge, 1200u, 0u));
    ASSERT_EQ_INT(DISPLAY_JOB_PAUSING, bridge.state.job_state);

    /* Send set_mode deep -> cmd_id=2, enters PENDING */
    ASSERT_EQ_INT(DISPLAY_BRIDGE_OK,
                  display_bridge_send_cmd(&bridge, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_DEEP, &cmd_id));
    ASSERT_EQ_UINT(2u, cmd_id);
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_PENDING, bridge.state.mode_switch_status);
    tx_n = display_loopback_pop_tx(&ctx, (uint8_t *)tx_buf, sizeof(tx_buf) - 1u);
    tx_buf[tx_n] = '\0';
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"cmd\",\"cmd_id\":2,\"action\":\"set_mode\",\"mode\":\"deep\"}\n", tx_buf);

    /* Receive matching ACK -> confirms default_mode=deep while job_mode stays standard */
    display_loopback_push_rx(&ctx, (const uint8_t *)ack_mode, strlen(ack_mode));
    ASSERT_TRUE(display_bridge_step(&bridge, 1400u, 0u));
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_CONFIRMED, bridge.state.mode_switch_status);
    ASSERT_TRUE(bridge.state.next_job_effective_hint);
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, bridge.state.job_mode);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, bridge.state.default_mode);

    /* 5s timeout from mode ACK (t=1400 + 5000 = 6400) auto-clears mode hint while staying online */
    ASSERT_FALSE(display_bridge_step(&bridge, 6399u, 0u));
    ASSERT_TRUE(bridge.state.next_job_effective_hint);
    ASSERT_TRUE(display_bridge_step(&bridge, 6400u, 0u));
    ASSERT_FALSE(bridge.state.next_job_effective_hint);
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_IDLE, bridge.state.mode_switch_status);
    ASSERT_TRUE(bridge.state.link_online);

    /* 6s timeout from last valid RX (t=1400 + 6000 = 7400) -> transitions offline */
    ASSERT_FALSE(display_bridge_step(&bridge, 7399u, 0u));
    ASSERT_TRUE(bridge.state.link_online);

    ASSERT_TRUE(display_bridge_step(&bridge, 7400u, 0u));
    ASSERT_FALSE(bridge.state.link_online);
    ASSERT_EQ_INT(DISPLAY_HEADER_OFFLINE, bridge.state.header_status);
    /* Last known values preserved, controls disabled */
    ASSERT_EQ_UINT(1u, bridge.state.seg_done);
    ASSERT_EQ_UINT(4u, bridge.state.seg_total);
    ASSERT_FALSE(bridge.state.controls.can_cancel);
    ASSERT_FALSE(bridge.state.controls.can_set_mode);

    /* Commands blocked again while offline */
    ASSERT_EQ_INT(DISPLAY_BRIDGE_ERR_OFFLINE,
                  display_bridge_send_cmd(&bridge, DISPLAY_ACTION_CANCEL, DISPLAY_MODE_NONE, &cmd_id));

    display_bridge_close(&bridge);
}

/* --------------------------------------------------------------------------
 * Test 4: Transport write/read error resilience (never crashes or mutates cmd)
 * -------------------------------------------------------------------------- */
static void test_bridge_transport_error_resilience(void) {
    display_transport_t t;
    display_loopback_ctx_t ctx;
    display_bridge_t bridge;
    uint32_t cmd_id = 0;
    const char *hb_ready =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"10.0.0.2\",\"default_mode\":\"standard\"}\n";

    display_transport_loopback_init(&t, &ctx);
    display_bridge_init(&bridge, &t, "0.1.0");
    ASSERT_EQ_INT(0, display_bridge_open(&bridge));

    /* Bring online first */
    display_loopback_push_rx(&ctx, (const uint8_t *)hb_ready, strlen(hb_ready));
    ASSERT_TRUE(display_bridge_step(&bridge, 1000u, 0u));

    /* Inject write error on ping and cmd */
    ctx.force_write_error = true;
    ASSERT_FALSE(display_bridge_step(&bridge, 3000u, 0u));
    ASSERT_TRUE(bridge.tx_error_count >= 1u);

    ASSERT_EQ_INT(DISPLAY_BRIDGE_ERR_TX,
                  display_bridge_send_cmd(&bridge, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_CONSERVATIVE, &cmd_id));
    ASSERT_TRUE(bridge.tx_error_count >= 2u);
    ctx.force_write_error = false;

    /* Inject read error -> counted, does not corrupt state */
    ctx.force_read_error = true;
    ASSERT_FALSE(display_bridge_step(&bridge, 3100u, 0u));
    ASSERT_EQ_UINT(1u, bridge.rx_error_count);
    ASSERT_TRUE(bridge.state.link_online);

    display_bridge_close(&bridge);
}

int main(void) {
    printf("=== Transport & Bridge Host Tests ===\n");
    RUN_TEST(test_loopback_transport_ring_and_errors);
    RUN_TEST(test_bridge_ping_cadence_and_noisy_rx);
    RUN_TEST(test_bridge_commands_ack_and_offline_timeout);
    RUN_TEST(test_bridge_transport_error_resilience);

    printf("\nSummary: %d/%d passed\n", g_tests_run - g_tests_failed, g_tests_run);
    return (g_tests_failed == 0) ? 0 : 1;
}
