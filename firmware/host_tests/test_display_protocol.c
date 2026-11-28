#include "display_protocol.h"

#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef PROTOCOL_EXAMPLES_DIR
#define PROTOCOL_EXAMPLES_DIR "../../protocol/examples"
#endif

static int g_tests_run = 0;
static int g_tests_failed = 0;
static int g_current_failed = 0;

#define ASSERT_TRUE(cond)                                                          \
    do {                                                                           \
        if (!(cond)) {                                                             \
            fprintf(stderr, "  FAIL %s:%d: expected true: %s\n", __FILE__, __LINE__, #cond); \
            g_current_failed = 1;                                                  \
            return;                                                                \
        }                                                                          \
    } while (0)

#define ASSERT_FALSE(cond) ASSERT_TRUE(!(cond))

#define ASSERT_EQ_INT(expected, actual)                                            \
    do {                                                                           \
        int64_t _e = (int64_t)(expected);                                          \
        int64_t _a = (int64_t)(actual);                                            \
        if (_e != _a) {                                                            \
            fprintf(stderr, "  FAIL %s:%d: expected %" PRId64 ", got %" PRId64 " (%s)\n", \
                    __FILE__, __LINE__, _e, _a, #actual);                          \
            g_current_failed = 1;                                                  \
            return;                                                                \
        }                                                                          \
    } while (0)

#define ASSERT_EQ_UINT(expected, actual)                                           \
    do {                                                                           \
        uint64_t _e = (uint64_t)(expected);                                        \
        uint64_t _a = (uint64_t)(actual);                                          \
        if (_e != _a) {                                                            \
            fprintf(stderr, "  FAIL %s:%d: expected %" PRIu64 ", got %" PRIu64 " (%s)\n", \
                    __FILE__, __LINE__, _e, _a, #actual);                          \
            g_current_failed = 1;                                                  \
            return;                                                                \
        }                                                                          \
    } while (0)

#define ASSERT_EQ_STR(expected, actual)                                            \
    do {                                                                           \
        const char *_e = (expected);                                               \
        const char *_a = (actual);                                                 \
        if (_e == NULL || _a == NULL || strcmp(_e, _a) != 0) {                     \
            fprintf(stderr, "  FAIL %s:%d: expected \"%s\", got \"%s\"\n",         \
                    __FILE__, __LINE__, _e ? _e : "(null)", _a ? _a : "(null)");   \
            g_current_failed = 1;                                                  \
            return;                                                                \
        }                                                                          \
    } while (0)

#define ASSERT_NEAR(expected, actual, eps)                                         \
    do {                                                                           \
        double _e = (double)(expected);                                            \
        double _a = (double)(actual);                                              \
        if (fabs(_e - _a) > (double)(eps)) {                                       \
            fprintf(stderr, "  FAIL %s:%d: expected %.4f +/- %.4f, got %.4f\n",    \
                    __FILE__, __LINE__, _e, (double)(eps), _a);                    \
            g_current_failed = 1;                                                  \
            return;                                                                \
        }                                                                          \
    } while (0)

#define RUN_TEST(fn)                                                               \
    do {                                                                           \
        g_tests_run++;                                                             \
        g_current_failed = 0;                                                      \
        fn();                                                                      \
        if (g_current_failed) {                                                    \
            g_tests_failed++;                                                      \
            fprintf(stderr, "[FAIL] %s\n", #fn);                                   \
        } else {                                                                   \
            printf("[PASS] %s\n", #fn);                                            \
        }                                                                          \
    } while (0)

/* Helper: load file into heap buffer (test harness only; library itself uses zero heap) */
static uint8_t *load_file_bytes(const char *rel_name, size_t *out_len) {
    char path[512];
    FILE *fp;
    long sz;
    uint8_t *buf;

    snprintf(path, sizeof(path), "%s/%s", PROTOCOL_EXAMPLES_DIR, rel_name);
    fp = fopen(path, "rb");
    if (!fp) {
        fprintf(stderr, "  ERROR: could not open fixture file: %s\n", path);
        return NULL;
    }
    if (fseek(fp, 0, SEEK_END) != 0) {
        fclose(fp);
        return NULL;
    }
    sz = ftell(fp);
    if (sz < 0) {
        fclose(fp);
        return NULL;
    }
    rewind(fp);

    buf = (uint8_t *)malloc((size_t)sz + 1u);
    if (!buf) {
        fclose(fp);
        return NULL;
    }
    if (sz > 0 && fread(buf, 1u, (size_t)sz, fp) != (size_t)sz) {
        free(buf);
        fclose(fp);
        return NULL;
    }
    buf[sz] = '\0';
    fclose(fp);
    *out_len = (size_t)sz;
    return buf;
}

typedef struct {
    display_frame_t frames[32];
    size_t accepted;
    size_t rejected;
    size_t total_lines;
    display_parse_result_t results[32];
} replay_ctx_t;

static void on_replay_line(const char *line, size_t line_len, void *user_ctx) {
    replay_ctx_t *ctx = (replay_ctx_t *)user_ctx;
    display_frame_t frame;
    display_parse_result_t rc = display_parse_line(line, line_len, &frame);

    if (ctx->total_lines < 32u) {
        ctx->results[ctx->total_lines] = rc;
    }
    ctx->total_lines++;

    if (rc == DISPLAY_PARSE_OK) {
        if (ctx->accepted < 32u) {
            ctx->frames[ctx->accepted] = frame;
        }
        ctx->accepted++;
    } else {
        ctx->rejected++;
    }
}

/* --------------------------------------------------------------------------
 * Test 1: Replay protocol/examples/frames.jsonl (all 12 frames accepted)
 * -------------------------------------------------------------------------- */
static void test_replay_frames_jsonl(void) {
    size_t file_len = 0;
    uint8_t *bytes = load_file_bytes("frames.jsonl", &file_len);
    display_line_reader_t reader;
    replay_ctx_t ctx;
    size_t i;

    ASSERT_TRUE(bytes != NULL);
    memset(&ctx, 0, sizeof(ctx));
    display_line_reader_init(&reader);

    /* Feed byte-by-byte to exercise streaming assembly */
    for (i = 0; i < file_len; i++) {
        display_line_reader_feed(&reader, &bytes[i], 1u, on_replay_line, &ctx);
    }
    display_line_reader_flush(&reader, on_replay_line, &ctx);
    free(bytes);

    ASSERT_EQ_UINT(0u, reader.overflow_count);
    ASSERT_EQ_UINT(12u, ctx.total_lines);
    ASSERT_EQ_UINT(12u, ctx.accepted);
    ASSERT_EQ_UINT(0u, ctx.rejected);

    /* Line 1: heartbeat ready */
    ASSERT_EQ_INT(DISPLAY_FRAME_HEARTBEAT, ctx.frames[0].type);
    ASSERT_EQ_INT(DISPLAY_ENGINE_READY, ctx.frames[0].data.heartbeat.engine_state);
    ASSERT_EQ_STR("usb_serial", ctx.frames[0].data.heartbeat.transport);
    ASSERT_EQ_STR("192.168.1.50", ctx.frames[0].data.heartbeat.node_ip);
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, ctx.frames[0].data.heartbeat.default_mode);

    /* Line 2: heartbeat loading */
    ASSERT_EQ_INT(DISPLAY_FRAME_HEARTBEAT, ctx.frames[1].type);
    ASSERT_EQ_INT(DISPLAY_ENGINE_LOADING, ctx.frames[1].data.heartbeat.engine_state);

    /* Line 3: job_state running */
    ASSERT_EQ_INT(DISPLAY_FRAME_JOB_STATE, ctx.frames[2].type);
    ASSERT_EQ_INT(DISPLAY_JOB_RUNNING, ctx.frames[2].data.job_state.state);
    ASSERT_EQ_UINT(1u, ctx.frames[2].data.job_state.queue_len);
    ASSERT_EQ_UINT(2u, ctx.frames[2].data.job_state.seg_done);
    ASSERT_EQ_UINT(5u, ctx.frames[2].data.job_state.seg_total);
    ASSERT_EQ_UINT(40u, ctx.frames[2].data.job_state.progress_pct);
    ASSERT_NEAR(11.4, ctx.frames[2].data.job_state.tok_per_sec_est, 0.01);
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, ctx.frames[2].data.job_state.job_mode);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, ctx.frames[2].data.job_state.default_mode);

    /* Line 4: job_state idle with job_mode == "" */
    ASSERT_EQ_INT(DISPLAY_FRAME_JOB_STATE, ctx.frames[3].type);
    ASSERT_EQ_INT(DISPLAY_JOB_IDLE, ctx.frames[3].data.job_state.state);
    ASSERT_EQ_UINT(0u, ctx.frames[3].data.job_state.queue_len);
    ASSERT_EQ_UINT(0u, ctx.frames[3].data.job_state.seg_done);
    ASSERT_EQ_UINT(0u, ctx.frames[3].data.job_state.seg_total);
    ASSERT_EQ_UINT(0u, ctx.frames[3].data.job_state.progress_pct);
    ASSERT_NEAR(0.0, ctx.frames[3].data.job_state.tok_per_sec_est, 0.001);
    ASSERT_EQ_INT(DISPLAY_MODE_NONE, ctx.frames[3].data.job_state.job_mode);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, ctx.frames[3].data.job_state.default_mode);

    /* Line 5: stats */
    ASSERT_EQ_INT(DISPLAY_FRAME_STATS, ctx.frames[4].type);
    ASSERT_EQ_UINT(12u, ctx.frames[4].data.stats.total_jobs);
    ASSERT_EQ_UINT(18420u, ctx.frames[4].data.stats.total_chars);
    ASSERT_NEAR(10.8, ctx.frames[4].data.stats.avg_tok_per_sec, 0.01);
    ASSERT_NEAR(24.5, ctx.frames[4].data.stats.last_duration_s, 0.01);

    /* Line 6: ack ok=true */
    ASSERT_EQ_INT(DISPLAY_FRAME_ACK, ctx.frames[5].type);
    ASSERT_EQ_UINT(42u, ctx.frames[5].data.ack.cmd_id);
    ASSERT_TRUE(ctx.frames[5].data.ack.ok);
    ASSERT_EQ_INT(DISPLAY_JOB_PAUSING, ctx.frames[5].data.ack.state);
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, ctx.frames[5].data.ack.job_mode);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, ctx.frames[5].data.ack.default_mode);

    /* Line 7: ack ok=false */
    ASSERT_EQ_INT(DISPLAY_FRAME_ACK, ctx.frames[6].type);
    ASSERT_EQ_UINT(46u, ctx.frames[6].data.ack.cmd_id);
    ASSERT_FALSE(ctx.frames[6].data.ack.ok);
    ASSERT_EQ_INT(DISPLAY_JOB_CANCELLED, ctx.frames[6].data.ack.state);

    /* Line 8: ping */
    ASSERT_EQ_INT(DISPLAY_FRAME_PING, ctx.frames[7].type);
    ASSERT_EQ_STR("0.1.0", ctx.frames[7].data.ping.fw);

    /* Lines 9..12: cmd pause/resume/cancel/set_mode */
    ASSERT_EQ_INT(DISPLAY_FRAME_CMD, ctx.frames[8].type);
    ASSERT_EQ_UINT(42u, ctx.frames[8].data.cmd.cmd_id);
    ASSERT_EQ_INT(DISPLAY_ACTION_PAUSE, ctx.frames[8].data.cmd.action);

    ASSERT_EQ_INT(DISPLAY_FRAME_CMD, ctx.frames[9].type);
    ASSERT_EQ_UINT(43u, ctx.frames[9].data.cmd.cmd_id);
    ASSERT_EQ_INT(DISPLAY_ACTION_RESUME, ctx.frames[9].data.cmd.action);

    ASSERT_EQ_INT(DISPLAY_FRAME_CMD, ctx.frames[10].type);
    ASSERT_EQ_UINT(44u, ctx.frames[10].data.cmd.cmd_id);
    ASSERT_EQ_INT(DISPLAY_ACTION_CANCEL, ctx.frames[10].data.cmd.action);

    ASSERT_EQ_INT(DISPLAY_FRAME_CMD, ctx.frames[11].type);
    ASSERT_EQ_UINT(45u, ctx.frames[11].data.cmd.cmd_id);
    ASSERT_EQ_INT(DISPLAY_ACTION_SET_MODE, ctx.frames[11].data.cmd.action);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, ctx.frames[11].data.cmd.mode);
}

/* --------------------------------------------------------------------------
 * Test 2: Replay protocol/examples/noisy-boot.txt (3 accepted, 8 dropped)
 * -------------------------------------------------------------------------- */
static void test_replay_noisy_boot_txt(void) {
    size_t file_len = 0;
    uint8_t *bytes = load_file_bytes("noisy-boot.txt", &file_len);
    display_line_reader_t reader;
    replay_ctx_t ctx;

    ASSERT_TRUE(bytes != NULL);
    memset(&ctx, 0, sizeof(ctx));
    display_line_reader_init(&reader);

    /* Feed in uneven chunks */
    size_t off = 0;
    while (off < file_len) {
        size_t chunk = (file_len - off > 17u) ? 17u : (file_len - off);
        display_line_reader_feed(&reader, bytes + off, chunk, on_replay_line, &ctx);
        off += chunk;
    }
    display_line_reader_flush(&reader, on_replay_line, &ctx);
    free(bytes);

    ASSERT_EQ_UINT(11u, ctx.total_lines);
    ASSERT_EQ_UINT(3u, ctx.accepted);
    ASSERT_EQ_UINT(8u, ctx.rejected);

    /* Verify exact accepted frames per protocol/examples/README.md */
    ASSERT_EQ_INT(DISPLAY_FRAME_PING, ctx.frames[0].type);
    ASSERT_EQ_STR("0.1.0", ctx.frames[0].data.ping.fw);

    ASSERT_EQ_INT(DISPLAY_FRAME_CMD, ctx.frames[1].type);
    ASSERT_EQ_UINT(1u, ctx.frames[1].data.cmd.cmd_id);
    ASSERT_EQ_INT(DISPLAY_ACTION_PAUSE, ctx.frames[1].data.cmd.action);

    ASSERT_EQ_INT(DISPLAY_FRAME_CMD, ctx.frames[2].type);
    ASSERT_EQ_UINT(3u, ctx.frames[2].data.cmd.cmd_id);
    ASSERT_EQ_INT(DISPLAY_ACTION_SET_MODE, ctx.frames[2].data.cmd.action);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, ctx.frames[2].data.cmd.mode);

    /* Verify exact rejection reasons on lines 0..10 */
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_NOT_JSON, ctx.results[0]);     /* ESP-ROM:... */
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_NOT_JSON, ctx.results[1]);     /* Build:... */
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_NOT_JSON, ctx.results[2]);     /* rst:... */
    ASSERT_EQ_INT(DISPLAY_PARSE_OK, ctx.results[3]);               /* ping */
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_NOT_JSON, ctx.results[4]);     /* I (890) main:... */
    ASSERT_EQ_INT(DISPLAY_PARSE_OK, ctx.results[5]);               /* cmd pause */
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_NOT_JSON, ctx.results[6]);     /* {"broken_json": true (no closing }) */
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_BAD_VERSION, ctx.results[7]);  /* v:2 */
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_INVALID_FIELD, ctx.results[8]);/* action:reboot */
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_MISSING_TYPE, ctx.results[9]); /* missing type */
    ASSERT_EQ_INT(DISPLAY_PARSE_OK, ctx.results[10]);              /* cmd set_mode deep */
}

/* --------------------------------------------------------------------------
 * Test 3: Overlong line (> UART_RX_LINE_MAX = 1024) discard-until-LF & recovery
 * -------------------------------------------------------------------------- */
static void test_overlong_line_recovery(void) {
    display_protocol_rx_t rx;
    display_state_t state;
    char big_line[2500];
    const char *valid_after =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"10.0.0.8\",\"default_mode\":\"conservative\"}\n";
    const char *valid_before =
        "{\"v\":1,\"type\":\"stats\",\"total_jobs\":5,\"total_chars\":500,"
        "\"avg_tok_per_sec\":9.5,\"last_duration_s\":12.0}\n";
    size_t applied;

    display_protocol_rx_init(&rx);
    display_state_init(&state);

    /* First valid frame establishes state */
    applied = display_protocol_rx_feed(&rx, &state, (const uint8_t *)valid_before, strlen(valid_before), 1000u);
    ASSERT_EQ_UINT(1u, applied);
    ASSERT_EQ_UINT(5u, state.total_jobs);

    /* Construct a 2048-byte line without LF, then terminate with LF */
    memset(big_line, 'A', 2048u);
    big_line[0] = '{';
    big_line[2047] = '}';
    big_line[2048] = '\n';

    applied = display_protocol_rx_feed(&rx, &state, (const uint8_t *)big_line, 2049u, 1500u);
    ASSERT_EQ_UINT(0u, applied);
    ASSERT_EQ_UINT(1u, rx.overflow_lines);
    ASSERT_EQ_UINT(1u, rx.reader.overflow_count);
    ASSERT_FALSE(rx.reader.discarding_overflow);
    /* State untouched and last_rx_ms NOT refreshed by overflowed line */
    ASSERT_EQ_UINT(5u, state.total_jobs);
    ASSERT_EQ_UINT(1000u, state.last_rx_ms);

    /* Immediately feed a valid frame split across two chunks -> must recover cleanly! */
    applied = display_protocol_rx_feed(&rx, &state, (const uint8_t *)valid_after, 25u, 2000u);
    ASSERT_EQ_UINT(0u, applied);
    applied = display_protocol_rx_feed(&rx, &state,
                                       (const uint8_t *)(valid_after + 25u),
                                       strlen(valid_after) - 25u,
                                       2000u);
    ASSERT_EQ_UINT(1u, applied);
    ASSERT_TRUE(state.link_online);
    ASSERT_EQ_INT(DISPLAY_ENGINE_READY, state.engine_state);
    ASSERT_EQ_STR("10.0.0.8", state.node_ip);
    ASSERT_EQ_INT(DISPLAY_MODE_CONSERVATIVE, state.default_mode);
    ASSERT_EQ_UINT(2000u, state.last_rx_ms);

    /* Exact boundary: 1025 bytes (1 byte over UART_RX_LINE_MAX) followed by \n must overflow */
    memset(big_line, ' ', 1025u);
    big_line[1025] = '\n';
    applied = display_protocol_rx_feed(&rx, &state, (const uint8_t *)big_line, 1026u, 2500u);
    ASSERT_EQ_UINT(0u, applied);
    ASSERT_EQ_UINT(2u, rx.overflow_lines);

    /* Exact boundary: 1024 bytes (within UART_RX_LINE_MAX) padded valid JSON must succeed */
    {
        char exact_line[UART_RX_LINE_MAX + 2u];
        const char *core = "{\"v\":1,\"type\":\"stats\",\"total_jobs\":6,\"total_chars\":600,"
                           "\"avg_tok_per_sec\":10.0,\"last_duration_s\":11.0}";
        size_t core_len = strlen(core);
        size_t pad = UART_RX_LINE_MAX - core_len;
        memset(exact_line, ' ', pad);
        memcpy(exact_line + pad, core, core_len);
        exact_line[UART_RX_LINE_MAX] = '\n';
        applied = display_protocol_rx_feed(&rx, &state, (const uint8_t *)exact_line, UART_RX_LINE_MAX + 1u, 3000u);
        ASSERT_EQ_UINT(1u, applied);
        ASSERT_EQ_UINT(6u, state.total_jobs);
        ASSERT_EQ_UINT(2u, rx.overflow_lines); /* unchanged */
    }
}

/* --------------------------------------------------------------------------
 * Test 4: jsmn static token array overflow & malformed JSON rejection
 * -------------------------------------------------------------------------- */
static void test_jsmn_token_overflow_and_malformed_json(void) {
    display_frame_t frame;
    display_parse_result_t rc;
    char many_tokens[900];
    size_t pos = 0;
    int i;

    /* Build a valid JSON object under 1024 bytes with 40 key-value pairs = 81 tokens (> 64) */
    pos += (size_t)snprintf(many_tokens + pos, sizeof(many_tokens) - pos,
                            "{\"v\":1,\"type\":\"ping\",\"fw\":\"0.1.0\"");
    for (i = 0; i < 38; i++) {
        pos += (size_t)snprintf(many_tokens + pos, sizeof(many_tokens) - pos,
                                ",\"k%d\":%d", i, i);
    }
    pos += (size_t)snprintf(many_tokens + pos, sizeof(many_tokens) - pos, "}");
    ASSERT_TRUE(pos < UART_RX_LINE_MAX);

    rc = display_parse_line(many_tokens, pos, &frame);
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_TOKEN_OVERFLOW, rc);

    /* Broken JSON variants */
    {
        const char *bad_json[] = {
            "{\"v\":1,\"type\":\"ping\",\"fw\":\"0.1.0\",}",           /* trailing comma */
            "{\"v\":1,\"type\":\"ping\",\"fw\":\"0.1.0\"}{\"x\":1}",   /* concatenated objects */
            "{\"v\":1,\"type\":\"ping\",\"fw\":}",                     /* missing value */
            "{\"v\":1 \"type\":\"ping\",\"fw\":\"0.1.0\"}",            /* missing comma */
            "{\"v\":1,\"type\":\"ping\",\"fw\":\"0.1.0\" trailing}",   /* trailing garbage */
            "{unquoted:1,\"type\":\"ping\"}",                          /* unquoted key */
            "[1,2,3]",                                                 /* array, not object */
            "",                                                        /* empty */
            "   \t\r\n  ",                                             /* whitespace only */
            "{\"v\":1,\"type\":\"ping\",\"fw\":\"bad\\qescape\"}"      /* invalid escape */
        };
        for (i = 0; i < (int)(sizeof(bad_json) / sizeof(bad_json[0])); i++) {
            rc = display_parse_line(bad_json[i], strlen(bad_json[i]), &frame);
            ASSERT_TRUE(rc != DISPLAY_PARSE_OK);
        }
    }

    /* Embedded NUL byte must be rejected */
    {
        const char nul_frame[] = "{\"v\":1,\"type\":\"ping\",\0\"fw\":\"0.1.0\"}";
        rc = display_parse_line(nul_frame, sizeof(nul_frame) - 1u, &frame);
        ASSERT_TRUE(rc != DISPLAY_PARSE_OK);
    }

    /* Bad protocol version / missing or unknown type / invalid enums / bad numbers */
    {
        const char *invalid_protocol[] = {
            "{\"type\":\"ping\",\"fw\":\"0.1.0\"}", /* missing v */
            "{\"v\":0,\"type\":\"ping\",\"fw\":\"0.1.0\"}",
            "{\"v\":2,\"type\":\"ping\",\"fw\":\"0.1.0\"}",
            "{\"v\":\"1\",\"type\":\"ping\",\"fw\":\"0.1.0\"}",
            "{\"v\":1.0,\"type\":\"ping\",\"fw\":\"0.1.0\"}",
            "{\"v\":1,\"fw\":\"0.1.0\"}", /* missing type */
            "{\"v\":1,\"type\":123,\"fw\":\"0.1.0\"}",
            "{\"v\":1,\"type\":\"unknown_type\"}",
            /* heartbeat bad enums */
            "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"crashed\",\"transport\":\"usb_serial\",\"node_ip\":\"1.2.3.4\",\"default_mode\":\"standard\"}",
            "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\",\"transport\":\"usb_serial\",\"node_ip\":\"1.2.3.4\",\"default_mode\":\"turbo\"}",
            "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\",\"transport\":\"usb_serial\",\"node_ip\":\"1.2.3.4\",\"default_mode\":\"\"}",
            /* job_state bad enums / bounds */
            "{\"v\":1,\"type\":\"job_state\",\"state\":\"exploded\",\"queue_len\":0,\"seg_done\":0,\"seg_total\":0,\"progress_pct\":0,\"tok_per_sec_est\":0,\"job_mode\":\"\",\"default_mode\":\"standard\"}",
            "{\"v\":1,\"type\":\"job_state\",\"state\":\"running\",\"queue_len\":0,\"seg_done\":0,\"seg_total\":5,\"progress_pct\":101,\"tok_per_sec_est\":1.0,\"job_mode\":\"standard\",\"default_mode\":\"standard\"}",
            "{\"v\":1,\"type\":\"job_state\",\"state\":\"running\",\"queue_len\":-1,\"seg_done\":0,\"seg_total\":5,\"progress_pct\":10,\"tok_per_sec_est\":1.0,\"job_mode\":\"standard\",\"default_mode\":\"standard\"}",
            "{\"v\":1,\"type\":\"job_state\",\"state\":\"running\",\"queue_len\":0,\"seg_done\":0,\"seg_total\":5,\"progress_pct\":10,\"tok_per_sec_est\":-2.5,\"job_mode\":\"standard\",\"default_mode\":\"standard\"}",
            "{\"v\":1,\"type\":\"job_state\",\"state\":\"running\",\"queue_len\":0,\"seg_done\":0,\"seg_total\":5,\"progress_pct\":10,\"tok_per_sec_est\":1.0,\"job_mode\":\"invalid\",\"default_mode\":\"standard\"}",
            /* stats bad numbers */
            "{\"v\":1,\"type\":\"stats\",\"total_jobs\":12abc,\"total_chars\":100,\"avg_tok_per_sec\":1.0,\"last_duration_s\":1.0}",
            "{\"v\":1,\"type\":\"stats\",\"total_jobs\":1,\"total_chars\":-5,\"avg_tok_per_sec\":1.0,\"last_duration_s\":1.0}",
            /* ack bad ok type or state */
            "{\"v\":1,\"type\":\"ack\",\"cmd_id\":1,\"ok\":\"true\",\"state\":\"paused\",\"job_mode\":\"standard\",\"default_mode\":\"standard\"}",
            "{\"v\":1,\"type\":\"ack\",\"cmd_id\":0,\"ok\":true,\"state\":\"paused\",\"job_mode\":\"standard\",\"default_mode\":\"standard\"}",
            /* cmd bad action / missing mode for set_mode */
            "{\"v\":1,\"type\":\"cmd\",\"cmd_id\":1,\"action\":\"set_mode\"}",
            "{\"v\":1,\"type\":\"cmd\",\"cmd_id\":1,\"action\":\"set_mode\",\"mode\":\"\"}",
            "{\"v\":1,\"type\":\"cmd\",\"cmd_id\":1,\"action\":\"set_mode\",\"mode\":\"ultra\"}",
            "{\"v\":1,\"type\":\"cmd\",\"cmd_id\":0,\"action\":\"pause\"}"
        };
        for (i = 0; i < (int)(sizeof(invalid_protocol) / sizeof(invalid_protocol[0])); i++) {
            rc = display_parse_line(invalid_protocol[i], strlen(invalid_protocol[i]), &frame);
            if (rc == DISPLAY_PARSE_OK) {
                fprintf(stderr, "  unexpectedly accepted: %s\n", invalid_protocol[i]);
            }
            ASSERT_TRUE(rc != DISPLAY_PARSE_OK);
        }
    }

    /* Forward compatibility: extra unknown nested field inside valid frame is safely skipped */
    {
        const char *ext = "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
                          "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\","
                          "\"default_mode\":\"standard\",\"extra\":{\"a\":[1,2],\"b\":\"ok\"}}";
        rc = display_parse_line(ext, strlen(ext), &frame);
        ASSERT_EQ_INT(DISPLAY_PARSE_OK, rc);
        ASSERT_EQ_INT(DISPLAY_FRAME_HEARTBEAT, frame.type);
        ASSERT_EQ_INT(DISPLAY_ENGINE_READY, frame.data.heartbeat.engine_state);
    }
}

/* --------------------------------------------------------------------------
 * Test 5: Link state vs Engine state independence + 6s timeout & reconnect
 * -------------------------------------------------------------------------- */
static void test_link_engine_separation_and_timeout(void) {
    display_protocol_rx_t rx;
    display_state_t state;
    const char *hb_loading =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"loading\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n";
    const char *hb_error =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"error\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n";
    const char *hb_ready =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n";
    const char *js_running =
        "{\"v\":1,\"type\":\"job_state\",\"state\":\"running\",\"queue_len\":2,"
        "\"seg_done\":3,\"seg_total\":8,\"progress_pct\":37,\"tok_per_sec_est\":12.5,"
        "\"job_mode\":\"conservative\",\"default_mode\":\"deep\"}\n";
    const char *bad_noise = "ESP-ROM:esp32c3\n{\"v\":2,\"type\":\"heartbeat\"}\n";
    const char *uplink_ping = "{\"v\":1,\"type\":\"ping\",\"fw\":\"0.1.0\"}\n";

    display_protocol_rx_init(&rx);
    display_state_init(&state);

    /* Initially offline, engine unknown, all controls disabled */
    ASSERT_FALSE(state.link_online);
    ASSERT_EQ_INT(DISPLAY_ENGINE_UNKNOWN, state.engine_state);
    ASSERT_EQ_INT(DISPLAY_HEADER_OFFLINE, state.header_status);
    ASSERT_FALSE(state.controls.can_pause);
    ASSERT_FALSE(state.controls.can_resume);
    ASSERT_FALSE(state.controls.can_cancel);
    ASSERT_FALSE(state.controls.can_set_mode);

    /* Uplink ping on RX must NOT bring link online */
    ASSERT_EQ_UINT(0u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)uplink_ping, strlen(uplink_ping), 100u));
    ASSERT_FALSE(state.link_online);
    ASSERT_EQ_UINT(1u, rx.ignored_uplink_frames);

    /* Heartbeat with engine=loading -> link ONLINE, engine LOADING (NOT offline!) */
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)hb_loading, strlen(hb_loading), 1000u));
    ASSERT_TRUE(state.link_online);
    ASSERT_EQ_INT(DISPLAY_ENGINE_LOADING, state.engine_state);
    ASSERT_EQ_INT(DISPLAY_HEADER_ONLINE_ENGINE_NOT_READY, state.header_status);
    ASSERT_TRUE(state.controls.can_set_mode);

    /* Heartbeat with engine=error -> still link ONLINE, engine ERROR */
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)hb_error, strlen(hb_error), 2000u));
    ASSERT_TRUE(state.link_online);
    ASSERT_EQ_INT(DISPLAY_ENGINE_ERROR, state.engine_state);
    ASSERT_EQ_INT(DISPLAY_HEADER_ONLINE_ENGINE_NOT_READY, state.header_status);

    /* Heartbeat with engine=ready + job_state running */
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)hb_ready, strlen(hb_ready), 3000u));
    ASSERT_EQ_INT(DISPLAY_HEADER_ONLINE_READY, state.header_status);
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)js_running, strlen(js_running), 3500u));
    ASSERT_TRUE(state.controls.can_pause);
    ASSERT_FALSE(state.controls.can_resume);
    ASSERT_TRUE(state.controls.can_cancel);

    /* At t = 3500 + 5999 = 9499 ms -> still online */
    ASSERT_FALSE(display_state_tick(&state, 9499u));
    ASSERT_TRUE(state.link_online);
    ASSERT_TRUE(state.controls.can_pause);

    /* Noise/invalid frames do NOT extend timeout */
    ASSERT_EQ_UINT(0u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)bad_noise, strlen(bad_noise), 9499u));
    ASSERT_EQ_UINT(3500u, state.last_rx_ms);

    /* At t = 3500 + 6000 = 9500 ms -> transitions offline! */
    ASSERT_TRUE(display_state_tick(&state, 9500u));
    ASSERT_FALSE(state.link_online);
    ASSERT_EQ_INT(DISPLAY_HEADER_OFFLINE, state.header_status);

    /* Last state MUST be preserved while offline, and all controls disabled */
    ASSERT_EQ_INT(DISPLAY_ENGINE_READY, state.engine_state);
    ASSERT_EQ_INT(DISPLAY_JOB_RUNNING, state.job_state);
    ASSERT_EQ_UINT(3u, state.seg_done);
    ASSERT_EQ_UINT(8u, state.seg_total);
    ASSERT_EQ_UINT(37u, state.progress_pct);
    ASSERT_EQ_UINT(2u, state.queue_len);
    ASSERT_NEAR(12.5, state.tok_per_sec_est, 0.01);
    ASSERT_EQ_INT(DISPLAY_MODE_CONSERVATIVE, state.job_mode);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, state.default_mode);
    ASSERT_EQ_STR("192.168.1.50", state.node_ip);
    ASSERT_FALSE(state.controls.can_pause);
    ASSERT_FALSE(state.controls.can_resume);
    ASSERT_FALSE(state.controls.can_cancel);
    ASSERT_FALSE(state.controls.can_set_mode);
    ASSERT_FALSE(state.controls.pause_resume_enabled);

    /* Repeated tick while offline returns false (no new transition) */
    ASSERT_FALSE(display_state_tick(&state, 12000u));
    ASSERT_FALSE(state.link_online);

    /* Reconnect: valid frame immediately brings link back online & restores controls */
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)hb_ready, strlen(hb_ready), 15000u));
    ASSERT_TRUE(state.link_online);
    ASSERT_EQ_INT(DISPLAY_HEADER_ONLINE_READY, state.header_status);
    ASSERT_TRUE(state.controls.can_pause);
    ASSERT_TRUE(state.controls.can_cancel);
    ASSERT_TRUE(state.controls.can_set_mode);
}

/* --------------------------------------------------------------------------
 * Test 6: All job states -> exact control button availability
 * -------------------------------------------------------------------------- */
static void test_control_button_matrix(void) {
    display_state_t state;
    display_frame_t frame;

    struct {
        display_job_state_t st;
        bool pause;
        bool resume;
        bool cancel;
    } cases[] = {
        {DISPLAY_JOB_IDLE,      false, false, false},
        {DISPLAY_JOB_QUEUED,    false, false, false},
        {DISPLAY_JOB_RUNNING,   true,  false, true},
        {DISPLAY_JOB_PAUSING,   false, true,  true},
        {DISPLAY_JOB_PAUSED,    false, true,  true},
        {DISPLAY_JOB_COMPLETED, false, false, false},
        {DISPLAY_JOB_CANCELLED, false, false, false},
        {DISPLAY_JOB_FAILED,    false, false, false}
    };
    size_t i;

    display_state_init(&state);
    memset(&frame, 0, sizeof(frame));
    frame.type = DISPLAY_FRAME_JOB_STATE;
    frame.data.job_state.default_mode = DISPLAY_MODE_STANDARD;

    for (i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        frame.data.job_state.state = cases[i].st;
        ASSERT_TRUE(display_state_apply_frame(&state, &frame, 1000u + (uint64_t)i * 100u));
        ASSERT_EQ_INT(cases[i].pause, state.controls.can_pause);
        ASSERT_EQ_INT(cases[i].resume, state.controls.can_resume);
        ASSERT_EQ_INT(cases[i].cancel, state.controls.can_cancel);
        ASSERT_TRUE(state.controls.can_set_mode);
        ASSERT_EQ_INT(cases[i].pause || cases[i].resume, state.controls.pause_resume_enabled);
        ASSERT_EQ_INT(cases[i].resume, state.controls.pause_resume_is_resume);
    }
}

/* --------------------------------------------------------------------------
 * Test 7: cmd_id auto-increment, ping 2s scheduler, set_mode pending & ack
 * -------------------------------------------------------------------------- */
static void test_encoders_ping_timer_and_ack_matching(void) {
    display_state_t state;
    display_protocol_rx_t rx;
    char tx_buf[DISPLAY_TX_FRAME_MAX + 1u];
    size_t tx_len = 0;
    uint32_t cmd_id = 0;
    display_frame_t parsed;

    display_state_init(&state);
    display_protocol_rx_init(&rx);

    /* Periodic ping: fires immediately on boot, then every 2000ms */
    ASSERT_TRUE(display_state_should_send_ping(&state, 0u));
    ASSERT_TRUE(display_state_poll_ping(&state, 0u, "0.1.0", tx_buf, sizeof(tx_buf), &tx_len));
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"ping\",\"fw\":\"0.1.0\"}\n", tx_buf);
    ASSERT_EQ_UINT(strlen(tx_buf), tx_len);
    ASSERT_TRUE(tx_len <= DISPLAY_TX_FRAME_MAX);
    ASSERT_EQ_INT('\n', tx_buf[tx_len - 1u]);
    ASSERT_EQ_INT(DISPLAY_PARSE_OK, display_parse_line(tx_buf, tx_len, &parsed));
    ASSERT_EQ_INT(DISPLAY_FRAME_PING, parsed.type);
    ASSERT_EQ_STR("0.1.0", parsed.data.ping.fw);

    ASSERT_FALSE(display_state_should_send_ping(&state, 1999u));
    ASSERT_FALSE(display_state_poll_ping(&state, 1999u, "0.1.0", tx_buf, sizeof(tx_buf), &tx_len));
    ASSERT_TRUE(display_state_should_send_ping(&state, 2000u));
    ASSERT_TRUE(display_state_poll_ping(&state, 2000u, "0.1.0", tx_buf, sizeof(tx_buf), &tx_len));
    ASSERT_FALSE(display_state_should_send_ping(&state, 3999u));
    ASSERT_TRUE(display_state_should_send_ping(&state, 4000u));

    /* cmd_id starts at 1 and increments on each cmd */
    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&state, DISPLAY_ACTION_PAUSE, DISPLAY_MODE_NONE,
                                           tx_buf, sizeof(tx_buf), &tx_len, &cmd_id));
    ASSERT_EQ_UINT(1u, cmd_id);
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"cmd\",\"cmd_id\":1,\"action\":\"pause\"}\n", tx_buf);
    ASSERT_EQ_INT(DISPLAY_PARSE_OK, display_parse_line(tx_buf, tx_len, &parsed));
    ASSERT_EQ_INT(DISPLAY_FRAME_CMD, parsed.type);
    ASSERT_EQ_UINT(1u, parsed.data.cmd.cmd_id);
    ASSERT_EQ_INT(DISPLAY_ACTION_PAUSE, parsed.data.cmd.action);

    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&state, DISPLAY_ACTION_RESUME, DISPLAY_MODE_NONE,
                                           tx_buf, sizeof(tx_buf), &tx_len, &cmd_id));
    ASSERT_EQ_UINT(2u, cmd_id);
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"cmd\",\"cmd_id\":2,\"action\":\"resume\"}\n", tx_buf);

    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&state, DISPLAY_ACTION_CANCEL, DISPLAY_MODE_NONE,
                                           tx_buf, sizeof(tx_buf), &tx_len, &cmd_id));
    ASSERT_EQ_UINT(3u, cmd_id);
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"cmd\",\"cmd_id\":3,\"action\":\"cancel\"}\n", tx_buf);

    /* Send set_mode -> enters PENDING state */
    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&state, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_DEEP,
                                           tx_buf, sizeof(tx_buf), &tx_len, &cmd_id));
    ASSERT_EQ_UINT(4u, cmd_id);
    ASSERT_EQ_STR("{\"v\":1,\"type\":\"cmd\",\"cmd_id\":4,\"action\":\"set_mode\",\"mode\":\"deep\"}\n", tx_buf);
    ASSERT_EQ_INT(DISPLAY_PARSE_OK, display_parse_line(tx_buf, tx_len, &parsed));
    ASSERT_EQ_INT(DISPLAY_ACTION_SET_MODE, parsed.data.cmd.action);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, parsed.data.cmd.mode);

    ASSERT_EQ_UINT(4u, state.pending_cmd_id);
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_PENDING, state.mode_switch_status);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, state.pending_mode);
    ASSERT_FALSE(state.next_job_effective_hint);

    /* Unrelated ack (cmd_id=3) must NOT confirm pending set_mode(cmd_id=4) */
    {
        const char *old_ack =
            "{\"v\":1,\"type\":\"ack\",\"cmd_id\":3,\"ok\":true,"
            "\"state\":\"running\",\"job_mode\":\"standard\",\"default_mode\":\"standard\"}\n";
        ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)old_ack, strlen(old_ack), 5000u));
        ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_PENDING, state.mode_switch_status);
        ASSERT_FALSE(state.next_job_effective_hint);
        ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, state.job_mode);
        ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, state.default_mode);
    }

    /* Matching ack (cmd_id=4, ok=true) confirms set_mode -> "新任务生效" hint = true,
     * while preserving running job's locked job_mode="standard" vs new default_mode="deep"! */
    {
        const char *mode_ack =
            "{\"v\":1,\"type\":\"ack\",\"cmd_id\":4,\"ok\":true,"
            "\"state\":\"running\",\"job_mode\":\"standard\",\"default_mode\":\"deep\"}\n";
        ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)mode_ack, strlen(mode_ack), 5100u));
        ASSERT_EQ_UINT(0u, state.pending_cmd_id);
        ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_CONFIRMED, state.mode_switch_status);
        ASSERT_TRUE(state.next_job_effective_hint);
        ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, state.job_mode);
        ASSERT_EQ_INT(DISPLAY_MODE_DEEP, state.default_mode);
        ASSERT_TRUE(state.has_ack);
        ASSERT_EQ_UINT(4u, state.last_ack_cmd_id);
        ASSERT_TRUE(state.last_ack_ok);
    }

    /* UI can clear the "新任务生效" hint */
    display_state_clear_mode_hint(&state);
    ASSERT_FALSE(state.next_job_effective_hint);
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_IDLE, state.mode_switch_status);

    /* Rejected set_mode ack (ok=false) */
    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&state, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_CONSERVATIVE,
                                           tx_buf, sizeof(tx_buf), &tx_len, &cmd_id));
    ASSERT_EQ_UINT(5u, cmd_id);
    {
        const char *rej_ack =
            "{\"v\":1,\"type\":\"ack\",\"cmd_id\":5,\"ok\":false,"
            "\"state\":\"running\",\"job_mode\":\"standard\",\"default_mode\":\"deep\"}\n";
        ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)rej_ack, strlen(rej_ack), 5200u));
        ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_REJECTED, state.mode_switch_status);
        ASSERT_FALSE(state.next_job_effective_hint);
        ASSERT_EQ_INT(DISPLAY_MODE_DEEP, state.default_mode);
    }
}

/* --------------------------------------------------------------------------
 * Test 8: Encoder safety bounds & error cases
 * -------------------------------------------------------------------------- */
static void test_encoder_bounds_and_errors(void) {
    char small_buf[16];
    char big_buf[600];
    char long_fw[520];
    size_t len = 999u;

    /* Buffer too small */
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_TOO_LONG,
                  display_encode_ping("0.1.0", small_buf, sizeof(small_buf), &len));
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_TOO_LONG,
                  display_encode_cmd(1u, DISPLAY_ACTION_PAUSE, DISPLAY_MODE_NONE,
                                     small_buf, sizeof(small_buf), &len));

    /* Frame exceeding DISPLAY_TX_FRAME_MAX (512 bytes) rejected even if out_cap is larger */
    memset(long_fw, '1', sizeof(long_fw) - 1u);
    long_fw[sizeof(long_fw) - 1u] = '\0';
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_TOO_LONG,
                  display_encode_ping(long_fw, big_buf, sizeof(big_buf), &len));

    /* Invalid arguments */
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_INVALID_ARG,
                  display_encode_ping(NULL, big_buf, sizeof(big_buf), &len));
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_INVALID_ARG,
                  display_encode_ping("", big_buf, sizeof(big_buf), &len));
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_INVALID_ARG,
                  display_encode_ping("0.1\n0", big_buf, sizeof(big_buf), &len));
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_INVALID_ARG,
                  display_encode_cmd(0u, DISPLAY_ACTION_PAUSE, DISPLAY_MODE_NONE,
                                     big_buf, sizeof(big_buf), &len));
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_INVALID_ARG,
                  display_encode_cmd(1u, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_NONE,
                                     big_buf, sizeof(big_buf), &len));
    ASSERT_EQ_INT(DISPLAY_ENCODE_ERR_INVALID_ARG,
                  display_encode_cmd(1u, DISPLAY_ACTION_NONE, DISPLAY_MODE_NONE,
                                     big_buf, sizeof(big_buf), &len));
}

/* --------------------------------------------------------------------------
 * Test 9: Enum string helpers
 * -------------------------------------------------------------------------- */
static void test_enum_string_helpers(void) {
    ASSERT_EQ_STR("idle", display_job_state_to_str(DISPLAY_JOB_IDLE));
    ASSERT_EQ_STR("running", display_job_state_to_str(DISPLAY_JOB_RUNNING));
    ASSERT_EQ_STR("pausing", display_job_state_to_str(DISPLAY_JOB_PAUSING));
    ASSERT_EQ_STR("paused", display_job_state_to_str(DISPLAY_JOB_PAUSED));
    ASSERT_EQ_STR("completed", display_job_state_to_str(DISPLAY_JOB_COMPLETED));
    ASSERT_EQ_STR("cancelled", display_job_state_to_str(DISPLAY_JOB_CANCELLED));
    ASSERT_EQ_STR("failed", display_job_state_to_str(DISPLAY_JOB_FAILED));

    ASSERT_EQ_STR("ready", display_engine_state_to_str(DISPLAY_ENGINE_READY));
    ASSERT_EQ_STR("loading", display_engine_state_to_str(DISPLAY_ENGINE_LOADING));
    ASSERT_EQ_STR("error", display_engine_state_to_str(DISPLAY_ENGINE_ERROR));

    ASSERT_EQ_STR("conservative", display_mode_to_str(DISPLAY_MODE_CONSERVATIVE));
    ASSERT_EQ_STR("standard", display_mode_to_str(DISPLAY_MODE_STANDARD));
    ASSERT_EQ_STR("deep", display_mode_to_str(DISPLAY_MODE_DEEP));
    ASSERT_EQ_STR("", display_mode_to_str(DISPLAY_MODE_NONE));

    ASSERT_EQ_STR("pause", display_action_to_str(DISPLAY_ACTION_PAUSE));
    ASSERT_EQ_STR("resume", display_action_to_str(DISPLAY_ACTION_RESUME));
    ASSERT_EQ_STR("cancel", display_action_to_str(DISPLAY_ACTION_CANCEL));
    ASSERT_EQ_STR("set_mode", display_action_to_str(DISPLAY_ACTION_SET_MODE));
}

/* --------------------------------------------------------------------------
 * Test 10: State non-pollution on bad/overflow frames, frames.jsonl RX feed,
 *          reversed key order, reconnect snapshot, and static SRAM budget
 * -------------------------------------------------------------------------- */
static void test_state_non_pollution_and_reconnect_snapshot(void) {
    display_protocol_rx_t rx;
    display_state_t state;
    display_state_t snapshot_before;
    size_t file_len = 0;
    uint8_t *frames_bytes = load_file_bytes("frames.jsonl", &file_len);
    uint8_t *noisy_bytes = NULL;
    size_t noisy_len = 0;
    char overflow_tokens[900];
    size_t pos = 0;
    int i;

    ASSERT_TRUE(frames_bytes != NULL);
    display_protocol_rx_init(&rx);
    display_state_init(&state);

    /* Feed frames.jsonl into combined RX pipeline: 7 downlink applied, 5 uplink ignored */
    ASSERT_EQ_UINT(7u, display_protocol_rx_feed(&rx, &state, frames_bytes, file_len, 1000u));
    free(frames_bytes);
    ASSERT_EQ_UINT(7u, rx.accepted_frames);
    ASSERT_EQ_UINT(5u, rx.ignored_uplink_frames);
    ASSERT_EQ_UINT(0u, rx.rejected_frames);
    ASSERT_TRUE(state.link_online);
    ASSERT_EQ_INT(DISPLAY_ENGINE_LOADING, state.engine_state);
    ASSERT_EQ_STR("192.168.1.50", state.node_ip);
    ASSERT_EQ_STR("usb_serial", state.transport);
    ASSERT_EQ_UINT(12u, state.total_jobs);
    ASSERT_EQ_UINT(18420u, state.total_chars);
    ASSERT_EQ_INT(DISPLAY_JOB_CANCELLED, state.job_state);
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, state.job_mode);
    ASSERT_EQ_INT(DISPLAY_MODE_DEEP, state.default_mode);
    ASSERT_EQ_UINT(46u, state.last_ack_cmd_id);
    ASSERT_FALSE(state.last_ack_ok);

    /* Snapshot exact memory of display_state_t before bombarding with bad frames */
    snapshot_before = state;

    /* Feed entire noisy-boot.txt: none of its lines may pollute display_state_t */
    noisy_bytes = load_file_bytes("noisy-boot.txt", &noisy_len);
    ASSERT_TRUE(noisy_bytes != NULL);
    ASSERT_EQ_UINT(0u, display_protocol_rx_feed(&rx, &state, noisy_bytes, noisy_len, 2000u));
    free(noisy_bytes);

    /* Feed token-overflow frame */
    pos += (size_t)snprintf(overflow_tokens + pos, sizeof(overflow_tokens) - pos,
                            "{\"v\":1,\"type\":\"stats\",\"total_jobs\":99,\"total_chars\":99,"
                            "\"avg_tok_per_sec\":1.0,\"last_duration_s\":1.0");
    for (i = 0; i < 36; i++) {
        pos += (size_t)snprintf(overflow_tokens + pos, sizeof(overflow_tokens) - pos,
                                ",\"x%d\":%d", i, i);
    }
    pos += (size_t)snprintf(overflow_tokens + pos, sizeof(overflow_tokens) - pos, "}\n");
    ASSERT_EQ_UINT(0u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)overflow_tokens, pos, 2500u));
    ASSERT_EQ_INT(DISPLAY_PARSE_ERR_TOKEN_OVERFLOW, rx.last_parse_result);

    /* Byte-for-byte state equality: zero pollution! */
    ASSERT_EQ_INT(0, memcmp(&snapshot_before, &state, sizeof(state)));

    /* Keys in arbitrary/reversed order must parse cleanly */
    {
        const char *rev =
            "{\"default_mode\":\"conservative\",\"node_ip\":\"192.168.2.9\","
            "\"transport\":\"wifi\",\"engine_state\":\"ready\",\"type\":\"heartbeat\",\"v\":1}\n";
        ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)rev, strlen(rev), 3000u));
        ASSERT_EQ_INT(DISPLAY_ENGINE_READY, state.engine_state);
        ASSERT_EQ_INT(DISPLAY_MODE_CONSERVATIVE, state.default_mode);
        ASSERT_EQ_STR("wifi", state.transport);
        ASSERT_EQ_STR("192.168.2.9", state.node_ip);
    }

    /* Full offline -> reconnect snapshot (heartbeat -> job_state -> stats) */
    ASSERT_TRUE(display_state_tick(&state, 9000u));
    ASSERT_FALSE(state.link_online);
    {
        const char *reconnect_snapshot =
            "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
            "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n"
            "{\"v\":1,\"type\":\"job_state\",\"state\":\"paused\",\"queue_len\":2,"
            "\"seg_done\":3,\"seg_total\":5,\"progress_pct\":60,\"tok_per_sec_est\":0,"
            "\"job_mode\":\"deep\",\"default_mode\":\"standard\"}\n"
            "{\"v\":1,\"type\":\"stats\",\"total_jobs\":15,\"total_chars\":22000,"
            "\"avg_tok_per_sec\":11.2,\"last_duration_s\":19.8}\n";
        ASSERT_EQ_UINT(3u, display_protocol_rx_feed(&rx, &state,
                                                    (const uint8_t *)reconnect_snapshot,
                                                    strlen(reconnect_snapshot),
                                                    10000u));
        ASSERT_TRUE(state.link_online);
        ASSERT_EQ_INT(DISPLAY_HEADER_ONLINE_READY, state.header_status);
        ASSERT_EQ_INT(DISPLAY_JOB_PAUSED, state.job_state);
        ASSERT_EQ_UINT(2u, state.queue_len);
        ASSERT_EQ_UINT(3u, state.seg_done);
        ASSERT_EQ_UINT(5u, state.seg_total);
        ASSERT_EQ_UINT(60u, state.progress_pct);
        ASSERT_EQ_INT(DISPLAY_MODE_DEEP, state.job_mode);
        ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, state.default_mode);
        ASSERT_TRUE(state.controls.can_resume);
        ASSERT_FALSE(state.controls.can_pause);
        ASSERT_TRUE(state.controls.can_cancel);
        ASSERT_EQ_UINT(15u, state.total_jobs);
        ASSERT_EQ_UINT(22000u, state.total_chars);
        ASSERT_NEAR(11.2, state.avg_tok_per_sec, 0.01);
        ASSERT_NEAR(19.8, state.last_duration_s, 0.01);
    }

    /* Verify SRAM footprint stays strictly within spec Section 14 budget */
    ASSERT_TRUE(sizeof(display_line_reader_t) <= 1088u);
    ASSERT_TRUE(sizeof(display_state_t) <= 512u);
}

/* --------------------------------------------------------------------------
 * Test 11: Clear stale "新任务生效" hint on external mode change & 5s timeout
 * -------------------------------------------------------------------------- */
static void test_mode_hint_clears_on_external_change_and_5s_timeout(void) {
    display_protocol_rx_t rx;
    display_state_t state;
    char tx_buf[DISPLAY_TX_FRAME_MAX + 1u];
    size_t tx_len = 0u;
    uint32_t cmd_id = 0u;

    const char *hb_standard =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"standard\"}\n";
    const char *hb_deep =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"deep\"}\n";
    const char *hb_conservative =
        "{\"v\":1,\"type\":\"heartbeat\",\"engine_state\":\"ready\","
        "\"transport\":\"usb_serial\",\"node_ip\":\"192.168.1.50\",\"default_mode\":\"conservative\"}\n";
    const char *js_deep =
        "{\"v\":1,\"type\":\"job_state\",\"state\":\"idle\",\"queue_len\":0,"
        "\"seg_done\":0,\"seg_total\":0,\"progress_pct\":0,\"tok_per_sec_est\":0,"
        "\"job_mode\":\"\",\"default_mode\":\"deep\"}\n";
    const char *js_standard =
        "{\"v\":1,\"type\":\"job_state\",\"state\":\"idle\",\"queue_len\":0,"
        "\"seg_done\":0,\"seg_total\":0,\"progress_pct\":0,\"tok_per_sec_est\":0,"
        "\"job_mode\":\"\",\"default_mode\":\"standard\"}\n";

    display_protocol_rx_init(&rx);
    display_state_init(&state);

    /* Establish initial default_mode = standard */
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)hb_standard, strlen(hb_standard), 1000u));
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, state.default_mode);

    /* 1) Confirm set_mode -> deep at t=2000ms */
    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&state, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_DEEP,
                                           tx_buf, sizeof(tx_buf), &tx_len, &cmd_id));
    ASSERT_EQ_UINT(1u, cmd_id);
    {
        const char *ack_deep =
            "{\"v\":1,\"type\":\"ack\",\"cmd_id\":1,\"ok\":true,"
            "\"state\":\"idle\",\"job_mode\":\"\",\"default_mode\":\"deep\"}\n";
        ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)ack_deep, strlen(ack_deep), 2000u));
    }
    ASSERT_TRUE(state.next_job_effective_hint);
    ASSERT_EQ_UINT(2000u, state.mode_hint_set_ms);
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_CONFIRMED, state.mode_switch_status);

    /* Same default_mode in heartbeat/job_state does NOT clear hint prematurely */
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)hb_deep, strlen(hb_deep), 3000u));
    ASSERT_TRUE(state.next_job_effective_hint);
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)js_deep, strlen(js_deep), 3500u));
    ASSERT_TRUE(state.next_job_effective_hint);

    /* 2) Heartbeat delivering different default_mode (e.g. Web Workbench switch) clears hint immediately */
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)hb_conservative, strlen(hb_conservative), 4000u));
    ASSERT_FALSE(state.next_job_effective_hint);
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_IDLE, state.mode_switch_status);
    ASSERT_EQ_INT(DISPLAY_MODE_CONSERVATIVE, state.default_mode);

    /* 3) Confirm set_mode -> deep again, then job_state delivering different default_mode clears hint */
    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&state, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_DEEP,
                                           tx_buf, sizeof(tx_buf), &tx_len, &cmd_id));
    ASSERT_EQ_UINT(2u, cmd_id);
    {
        const char *ack_deep2 =
            "{\"v\":1,\"type\":\"ack\",\"cmd_id\":2,\"ok\":true,"
            "\"state\":\"idle\",\"job_mode\":\"\",\"default_mode\":\"deep\"}\n";
        ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)ack_deep2, strlen(ack_deep2), 5000u));
    }
    ASSERT_TRUE(state.next_job_effective_hint);
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)js_standard, strlen(js_standard), 5500u));
    ASSERT_FALSE(state.next_job_effective_hint);
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_IDLE, state.mode_switch_status);
    ASSERT_EQ_INT(DISPLAY_MODE_STANDARD, state.default_mode);

    /* 4) Auto-clear after 5000ms via display_state_tick() while link stays online */
    ASSERT_EQ_INT(DISPLAY_ENCODE_OK,
                  display_state_encode_cmd(&state, DISPLAY_ACTION_SET_MODE, DISPLAY_MODE_DEEP,
                                           tx_buf, sizeof(tx_buf), &tx_len, &cmd_id));
    ASSERT_EQ_UINT(3u, cmd_id);
    {
        const char *ack_deep3 =
            "{\"v\":1,\"type\":\"ack\",\"cmd_id\":3,\"ok\":true,"
            "\"state\":\"idle\",\"job_mode\":\"\",\"default_mode\":\"deep\"}\n";
        ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)ack_deep3, strlen(ack_deep3), 10000u));
    }
    ASSERT_TRUE(state.next_job_effective_hint);
    ASSERT_EQ_UINT(10000u, state.mode_hint_set_ms);

    /* Keep link fresh with same-mode heartbeat at t=14000; tick at 14999ms keeps hint */
    ASSERT_EQ_UINT(1u, display_protocol_rx_feed(&rx, &state, (const uint8_t *)hb_deep, strlen(hb_deep), 14000u));
    ASSERT_FALSE(display_state_tick(&state, 14999u));
    ASSERT_TRUE(state.next_job_effective_hint);
    ASSERT_TRUE(state.link_online);

    /* At t=15000ms (10000 + 5000) -> tick auto-clears hint and reports state changed */
    ASSERT_TRUE(display_state_tick(&state, 15000u));
    ASSERT_FALSE(state.next_job_effective_hint);
    ASSERT_EQ_INT(DISPLAY_MODE_SWITCH_IDLE, state.mode_switch_status);
    ASSERT_TRUE(state.link_online);

    /* Subsequent tick does not report change again */
    ASSERT_FALSE(display_state_tick(&state, 16000u));
}

int main(void) {
    printf("=== Display Protocol Host Tests (Testing Seam 2) ===\n");
    RUN_TEST(test_replay_frames_jsonl);
    RUN_TEST(test_replay_noisy_boot_txt);
    RUN_TEST(test_overlong_line_recovery);
    RUN_TEST(test_jsmn_token_overflow_and_malformed_json);
    RUN_TEST(test_link_engine_separation_and_timeout);
    RUN_TEST(test_control_button_matrix);
    RUN_TEST(test_encoders_ping_timer_and_ack_matching);
    RUN_TEST(test_encoder_bounds_and_errors);
    RUN_TEST(test_enum_string_helpers);
    RUN_TEST(test_state_non_pollution_and_reconnect_snapshot);
    RUN_TEST(test_mode_hint_clears_on_external_change_and_5s_timeout);

    printf("\nSummary: %d/%d passed\n", g_tests_run - g_tests_failed, g_tests_run);
    return (g_tests_failed == 0) ? 0 : 1;
}
