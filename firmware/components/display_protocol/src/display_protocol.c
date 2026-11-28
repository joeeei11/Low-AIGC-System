#include "display_protocol.h"

#define JSMN_STATIC
#define JSMN_STRICT
#include "jsmn.h"

#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DISPLAY_JSON_MAX_DEPTH 8

/* --------------------------------------------------------------------------
 * Internal helpers: whitespace, JSON validation, primitive & enum parsing
 * -------------------------------------------------------------------------- */

static bool is_json_ws(char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

static bool is_ascii_digit(char c) {
    return c >= '0' && c <= '9';
}

static int tok_raw_start(const jsmntok_t *tok) {
    return (tok->type == JSMN_STRING) ? (tok->start - 1) : tok->start;
}

static int tok_raw_end(const jsmntok_t *tok) {
    return (tok->type == JSMN_STRING) ? (tok->end + 1) : tok->end;
}

static bool span_only_ws(const char *s, int from, int to) {
    int i;
    if (from < 0 || to < from) {
        return false;
    }
    for (i = from; i < to; i++) {
        if (!is_json_ws(s[i])) {
            return false;
        }
    }
    return true;
}

static bool span_single_delim(const char *s, int from, int to, char delim) {
    int i;
    bool seen = false;
    if (from < 0 || to < from) {
        return false;
    }
    for (i = from; i < to; i++) {
        if (s[i] == delim) {
            if (seen) {
                return false;
            }
            seen = true;
        } else if (!is_json_ws(s[i])) {
            return false;
        }
    }
    return seen;
}

static bool is_valid_json_number(const char *s, size_t len) {
    size_t i = 0;
    if (len == 0) {
        return false;
    }
    if (s[i] == '-') {
        i++;
        if (i >= len) {
            return false;
        }
    }
    if (s[i] == '0') {
        i++;
    } else if (s[i] >= '1' && s[i] <= '9') {
        i++;
        while (i < len && is_ascii_digit(s[i])) {
            i++;
        }
    } else {
        return false;
    }

    if (i < len && s[i] == '.') {
        i++;
        if (i >= len || !is_ascii_digit(s[i])) {
            return false;
        }
        while (i < len && is_ascii_digit(s[i])) {
            i++;
        }
    }

    if (i < len && (s[i] == 'e' || s[i] == 'E')) {
        i++;
        if (i < len && (s[i] == '+' || s[i] == '-')) {
            i++;
        }
        if (i >= len || !is_ascii_digit(s[i])) {
            return false;
        }
        while (i < len && is_ascii_digit(s[i])) {
            i++;
        }
    }

    return i == len;
}

static bool is_valid_json_primitive(const char *s, size_t len) {
    if (len == 4u && memcmp(s, "true", 4u) == 0) {
        return true;
    }
    if (len == 5u && memcmp(s, "false", 5u) == 0) {
        return true;
    }
    if (len == 4u && memcmp(s, "null", 4u) == 0) {
        return true;
    }
    return is_valid_json_number(s, len);
}

static bool validate_json_tree(const char *js,
                               int js_len,
                               const jsmntok_t *tokens,
                               int num_tokens,
                               int idx,
                               int depth,
                               int *out_next_idx) {
    const jsmntok_t *t;
    int cur;
    int i;

    if (depth > DISPLAY_JSON_MAX_DEPTH || idx < 0 || idx >= num_tokens) {
        return false;
    }
    t = &tokens[idx];
    if (t->start < 0 || t->end < t->start || t->end > js_len) {
        return false;
    }

    switch (t->type) {
    case JSMN_PRIMITIVE:
        if (!is_valid_json_primitive(js + t->start, (size_t)(t->end - t->start))) {
            return false;
        }
        *out_next_idx = idx + 1;
        return true;

    case JSMN_STRING:
        if (t->start < 1 || t->end >= js_len) {
            return false;
        }
        *out_next_idx = idx + 1;
        return true;

    case JSMN_ARRAY: {
        int prev_end = t->start + 1;
        cur = idx + 1;
        for (i = 0; i < t->size; i++) {
            int next_idx = 0;
            int elem_start;
            if (cur >= num_tokens) {
                return false;
            }
            elem_start = tok_raw_start(&tokens[cur]);
            if (i == 0) {
                if (!span_only_ws(js, prev_end, elem_start)) {
                    return false;
                }
            } else {
                if (!span_single_delim(js, prev_end, elem_start, ',')) {
                    return false;
                }
            }
            if (!validate_json_tree(js, js_len, tokens, num_tokens, cur, depth + 1, &next_idx)) {
                return false;
            }
            prev_end = tok_raw_end(&tokens[cur]);
            cur = next_idx;
        }
        if (!span_only_ws(js, prev_end, t->end - 1)) {
            return false;
        }
        *out_next_idx = cur;
        return true;
    }

    case JSMN_OBJECT: {
        int prev_end = t->start + 1;
        cur = idx + 1;
        for (i = 0; i < t->size; i++) {
            int val_idx;
            int next_idx = 0;
            const jsmntok_t *ktok;
            const jsmntok_t *vtok;

            if (cur + 1 >= num_tokens) {
                return false;
            }
            ktok = &tokens[cur];
            if (ktok->type != JSMN_STRING || ktok->size != 1) {
                return false;
            }
            if (i == 0) {
                if (!span_only_ws(js, prev_end, tok_raw_start(ktok))) {
                    return false;
                }
            } else {
                if (!span_single_delim(js, prev_end, tok_raw_start(ktok), ',')) {
                    return false;
                }
            }

            val_idx = cur + 1;
            vtok = &tokens[val_idx];
            if (!span_single_delim(js, tok_raw_end(ktok), tok_raw_start(vtok), ':')) {
                return false;
            }
            if (!validate_json_tree(js, js_len, tokens, num_tokens, val_idx, depth + 1, &next_idx)) {
                return false;
            }
            prev_end = tok_raw_end(vtok);
            cur = next_idx;
        }
        if (!span_only_ws(js, prev_end, t->end - 1)) {
            return false;
        }
        *out_next_idx = cur;
        return true;
    }

    default:
        return false;
    }
}

static int skip_token(const jsmntok_t *tokens, int num_tokens, int idx) {
    int i;
    int cur;
    if (idx < 0 || idx >= num_tokens) {
        return num_tokens;
    }
    switch (tokens[idx].type) {
    case JSMN_PRIMITIVE:
    case JSMN_STRING:
        return idx + 1;
    case JSMN_ARRAY:
        cur = idx + 1;
        for (i = 0; i < tokens[idx].size && cur < num_tokens; i++) {
            cur = skip_token(tokens, num_tokens, cur);
        }
        return cur;
    case JSMN_OBJECT:
        cur = idx + 1;
        for (i = 0; i < tokens[idx].size && cur < num_tokens; i++) {
            cur = skip_token(tokens, num_tokens, cur); /* key */
            cur = skip_token(tokens, num_tokens, cur); /* value */
        }
        return cur;
    default:
        return num_tokens;
    }
}

static bool tok_eq_str(const char *js, const jsmntok_t *tok, const char *lit) {
    size_t lit_len;
    size_t tok_len;
    if (tok->type != JSMN_STRING) {
        return false;
    }
    lit_len = strlen(lit);
    tok_len = (size_t)(tok->end - tok->start);
    return (tok_len == lit_len) && (memcmp(js + tok->start, lit, lit_len) == 0);
}

static bool parse_json_string(const char *js, const jsmntok_t *tok, char *dst, size_t dst_cap) {
    size_t i = 0;
    size_t out = 0;
    size_t len;

    if (tok->type != JSMN_STRING || dst == NULL || dst_cap == 0) {
        return false;
    }
    len = (size_t)(tok->end - tok->start);
    while (i < len) {
        char c = js[tok->start + (int)i];
        if (c == '\\') {
            i++;
            if (i >= len) {
                return false;
            }
            switch (js[tok->start + (int)i]) {
            case '\"': c = '\"'; break;
            case '\\': c = '\\'; break;
            case '/':  c = '/';  break;
            case 'b':  c = '\b'; break;
            case 'f':  c = '\f'; break;
            case 'n':  c = '\n'; break;
            case 'r':  c = '\r'; break;
            case 't':  c = '\t'; break;
            default:
                /* \uXXXX escapes are not expected in ASCII protocol fields */
                return false;
            }
        }
        if (out + 1u >= dst_cap) {
            return false;
        }
        dst[out++] = c;
        i++;
    }
    dst[out] = '\0';
    return true;
}

static bool parse_json_uint64(const char *js, const jsmntok_t *tok, uint64_t *out) {
    size_t len;
    size_t i;
    uint64_t val = 0;
    const char *s;

    if (tok->type != JSMN_PRIMITIVE) {
        return false;
    }
    s = js + tok->start;
    len = (size_t)(tok->end - tok->start);
    if (len == 0) {
        return false;
    }
    if (len > 1u && s[0] == '0') {
        return false;
    }
    for (i = 0; i < len; i++) {
        uint64_t d;
        if (!is_ascii_digit(s[i])) {
            return false;
        }
        d = (uint64_t)(s[i] - '0');
        if (val > (UINT64_MAX - d) / 10u) {
            return false;
        }
        val = val * 10u + d;
    }
    *out = val;
    return true;
}

static bool parse_json_uint32(const char *js, const jsmntok_t *tok, uint32_t *out) {
    uint64_t v = 0;
    if (!parse_json_uint64(js, tok, &v) || v > UINT32_MAX) {
        return false;
    }
    *out = (uint32_t)v;
    return true;
}

static bool parse_json_nonneg_float(const char *js, const jsmntok_t *tok, float *out) {
    char buf[48];
    size_t len;
    char *endp = NULL;
    double v;
    const char *s;

    if (tok->type != JSMN_PRIMITIVE) {
        return false;
    }
    s = js + tok->start;
    len = (size_t)(tok->end - tok->start);
    if (len == 0 || len >= sizeof(buf) || s[0] == '-') {
        return false;
    }
    if (!is_valid_json_number(s, len)) {
        return false;
    }
    memcpy(buf, s, len);
    buf[len] = '\0';
    v = strtod(buf, &endp);
    if (endp != buf + len || !isfinite(v) || v < 0.0) {
        return false;
    }
    *out = (float)v;
    return true;
}

static bool parse_json_bool(const char *js, const jsmntok_t *tok, bool *out) {
    size_t len;
    const char *s;
    if (tok->type != JSMN_PRIMITIVE) {
        return false;
    }
    s = js + tok->start;
    len = (size_t)(tok->end - tok->start);
    if (len == 4u && memcmp(s, "true", 4u) == 0) {
        *out = true;
        return true;
    }
    if (len == 5u && memcmp(s, "false", 5u) == 0) {
        *out = false;
        return true;
    }
    return false;
}

static bool parse_engine_state_enum(const char *s, display_engine_state_t *out) {
    if (strcmp(s, "ready") == 0) {
        *out = DISPLAY_ENGINE_READY;
        return true;
    }
    if (strcmp(s, "loading") == 0) {
        *out = DISPLAY_ENGINE_LOADING;
        return true;
    }
    if (strcmp(s, "error") == 0) {
        *out = DISPLAY_ENGINE_ERROR;
        return true;
    }
    return false;
}

static bool parse_job_state_enum(const char *s, display_job_state_t *out) {
    if (strcmp(s, "idle") == 0)      { *out = DISPLAY_JOB_IDLE;      return true; }
    if (strcmp(s, "queued") == 0)    { *out = DISPLAY_JOB_QUEUED;    return true; }
    if (strcmp(s, "running") == 0)   { *out = DISPLAY_JOB_RUNNING;   return true; }
    if (strcmp(s, "pausing") == 0)   { *out = DISPLAY_JOB_PAUSING;   return true; }
    if (strcmp(s, "paused") == 0)    { *out = DISPLAY_JOB_PAUSED;    return true; }
    if (strcmp(s, "completed") == 0) { *out = DISPLAY_JOB_COMPLETED; return true; }
    if (strcmp(s, "cancelled") == 0) { *out = DISPLAY_JOB_CANCELLED; return true; }
    if (strcmp(s, "failed") == 0)    { *out = DISPLAY_JOB_FAILED;    return true; }
    return false;
}

static bool parse_mode_enum(const char *s, bool allow_empty, display_mode_t *out) {
    if (allow_empty && s[0] == '\0') {
        *out = DISPLAY_MODE_NONE;
        return true;
    }
    if (strcmp(s, "conservative") == 0) { *out = DISPLAY_MODE_CONSERVATIVE; return true; }
    if (strcmp(s, "standard") == 0)     { *out = DISPLAY_MODE_STANDARD;     return true; }
    if (strcmp(s, "deep") == 0)         { *out = DISPLAY_MODE_DEEP;         return true; }
    return false;
}

static bool parse_action_enum(const char *s, display_action_t *out) {
    if (strcmp(s, "pause") == 0)    { *out = DISPLAY_ACTION_PAUSE;    return true; }
    if (strcmp(s, "resume") == 0)   { *out = DISPLAY_ACTION_RESUME;   return true; }
    if (strcmp(s, "cancel") == 0)   { *out = DISPLAY_ACTION_CANCEL;   return true; }
    if (strcmp(s, "set_mode") == 0) { *out = DISPLAY_ACTION_SET_MODE; return true; }
    return false;
}

static bool parse_frame_type_enum(const char *s, display_frame_type_t *out) {
    if (strcmp(s, "heartbeat") == 0) { *out = DISPLAY_FRAME_HEARTBEAT; return true; }
    if (strcmp(s, "job_state") == 0) { *out = DISPLAY_FRAME_JOB_STATE; return true; }
    if (strcmp(s, "stats") == 0)     { *out = DISPLAY_FRAME_STATS;     return true; }
    if (strcmp(s, "ack") == 0)       { *out = DISPLAY_FRAME_ACK;       return true; }
    if (strcmp(s, "ping") == 0)      { *out = DISPLAY_FRAME_PING;      return true; }
    if (strcmp(s, "cmd") == 0)       { *out = DISPLAY_FRAME_CMD;       return true; }
    return false;
}

/* --------------------------------------------------------------------------
 * Line receiver (fixed static buffer, discard-until-LF overflow recovery)
 * -------------------------------------------------------------------------- */

void display_line_reader_init(display_line_reader_t *reader) {
    if (reader != NULL) {
        memset(reader, 0, sizeof(*reader));
    }
}

void display_line_reader_feed(display_line_reader_t *reader,
                              const uint8_t *data,
                              size_t len,
                              display_line_cb_t on_line,
                              void *user_ctx) {
    size_t i;
    if (reader == NULL || data == NULL || len == 0) {
        return;
    }

    for (i = 0; i < len; i++) {
        uint8_t b = data[i];
        if (b == (uint8_t)'\n') {
            if (reader->discarding_overflow) {
                reader->discarding_overflow = false;
                reader->len = 0;
            } else {
                reader->buf[reader->len] = '\0';
                if (on_line != NULL) {
                    on_line(reader->buf, reader->len, user_ctx);
                }
                reader->len = 0;
            }
        } else {
            if (reader->discarding_overflow) {
                continue;
            }
            if (reader->len >= UART_RX_LINE_MAX) {
                reader->discarding_overflow = true;
                reader->len = 0;
                reader->overflow_count++;
                continue;
            }
            reader->buf[reader->len++] = (char)b;
        }
    }
}

void display_line_reader_flush(display_line_reader_t *reader,
                               display_line_cb_t on_line,
                               void *user_ctx) {
    if (reader == NULL) {
        return;
    }
    if (reader->discarding_overflow) {
        reader->discarding_overflow = false;
        reader->len = 0;
        return;
    }
    if (reader->len > 0) {
        reader->buf[reader->len] = '\0';
        if (on_line != NULL) {
            on_line(reader->buf, reader->len, user_ctx);
        }
        reader->len = 0;
    }
}

/* --------------------------------------------------------------------------
 * Strict JSON-Lines v1 frame parser (jsmn static token array)
 * -------------------------------------------------------------------------- */

static display_parse_result_t parse_heartbeat_fields(const char *js,
                                                     const jsmntok_t *tokens,
                                                     int num_tokens,
                                                     display_heartbeat_t *hb) {
    unsigned int seen = 0;
    int i;
    int cur = 1;

    for (i = 0; i < tokens[0].size; i++) {
        const jsmntok_t *ktok = &tokens[cur];
        const jsmntok_t *vtok = &tokens[cur + 1];
        char tmp[32];

        if (tok_eq_str(js, ktok, "engine_state")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_engine_state_enum(tmp, &hb->engine_state)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 0);
        } else if (tok_eq_str(js, ktok, "transport")) {
            if (!parse_json_string(js, vtok, hb->transport, sizeof(hb->transport))) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 1);
        } else if (tok_eq_str(js, ktok, "node_ip")) {
            if (!parse_json_string(js, vtok, hb->node_ip, sizeof(hb->node_ip))) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 2);
        } else if (tok_eq_str(js, ktok, "default_mode")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_mode_enum(tmp, false, &hb->default_mode)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 3);
        }
        cur = skip_token(tokens, num_tokens, cur + 1);
    }

    return (seen == 0x0Fu) ? DISPLAY_PARSE_OK : DISPLAY_PARSE_ERR_MISSING_FIELD;
}

static display_parse_result_t parse_job_state_fields(const char *js,
                                                     const jsmntok_t *tokens,
                                                     int num_tokens,
                                                     display_job_state_frame_t *js_frame) {
    unsigned int seen = 0;
    int i;
    int cur = 1;

    for (i = 0; i < tokens[0].size; i++) {
        const jsmntok_t *ktok = &tokens[cur];
        const jsmntok_t *vtok = &tokens[cur + 1];
        char tmp[32];
        uint32_t u32 = 0;

        if (tok_eq_str(js, ktok, "state")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_job_state_enum(tmp, &js_frame->state)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 0);
        } else if (tok_eq_str(js, ktok, "queue_len")) {
            if (!parse_json_uint32(js, vtok, &js_frame->queue_len)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 1);
        } else if (tok_eq_str(js, ktok, "seg_done")) {
            if (!parse_json_uint32(js, vtok, &js_frame->seg_done)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 2);
        } else if (tok_eq_str(js, ktok, "seg_total")) {
            if (!parse_json_uint32(js, vtok, &js_frame->seg_total)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 3);
        } else if (tok_eq_str(js, ktok, "progress_pct")) {
            if (!parse_json_uint32(js, vtok, &u32) || u32 > 100u) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            js_frame->progress_pct = (uint8_t)u32;
            seen |= (1u << 4);
        } else if (tok_eq_str(js, ktok, "tok_per_sec_est")) {
            if (!parse_json_nonneg_float(js, vtok, &js_frame->tok_per_sec_est)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 5);
        } else if (tok_eq_str(js, ktok, "job_mode")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_mode_enum(tmp, true, &js_frame->job_mode)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 6);
        } else if (tok_eq_str(js, ktok, "default_mode")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_mode_enum(tmp, false, &js_frame->default_mode)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 7);
        }
        cur = skip_token(tokens, num_tokens, cur + 1);
    }

    return (seen == 0xFFu) ? DISPLAY_PARSE_OK : DISPLAY_PARSE_ERR_MISSING_FIELD;
}

static display_parse_result_t parse_stats_fields(const char *js,
                                                 const jsmntok_t *tokens,
                                                 int num_tokens,
                                                 display_stats_frame_t *st) {
    unsigned int seen = 0;
    int i;
    int cur = 1;

    for (i = 0; i < tokens[0].size; i++) {
        const jsmntok_t *ktok = &tokens[cur];
        const jsmntok_t *vtok = &tokens[cur + 1];

        if (tok_eq_str(js, ktok, "total_jobs")) {
            if (!parse_json_uint32(js, vtok, &st->total_jobs)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 0);
        } else if (tok_eq_str(js, ktok, "total_chars")) {
            if (!parse_json_uint64(js, vtok, &st->total_chars)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 1);
        } else if (tok_eq_str(js, ktok, "avg_tok_per_sec")) {
            if (!parse_json_nonneg_float(js, vtok, &st->avg_tok_per_sec)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 2);
        } else if (tok_eq_str(js, ktok, "last_duration_s")) {
            if (!parse_json_nonneg_float(js, vtok, &st->last_duration_s)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 3);
        }
        cur = skip_token(tokens, num_tokens, cur + 1);
    }

    return (seen == 0x0Fu) ? DISPLAY_PARSE_OK : DISPLAY_PARSE_ERR_MISSING_FIELD;
}

static display_parse_result_t parse_ack_fields(const char *js,
                                               const jsmntok_t *tokens,
                                               int num_tokens,
                                               display_ack_frame_t *ack) {
    unsigned int seen = 0;
    int i;
    int cur = 1;

    for (i = 0; i < tokens[0].size; i++) {
        const jsmntok_t *ktok = &tokens[cur];
        const jsmntok_t *vtok = &tokens[cur + 1];
        char tmp[32];

        if (tok_eq_str(js, ktok, "cmd_id")) {
            if (!parse_json_uint32(js, vtok, &ack->cmd_id) || ack->cmd_id == 0u) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 0);
        } else if (tok_eq_str(js, ktok, "ok")) {
            if (!parse_json_bool(js, vtok, &ack->ok)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 1);
        } else if (tok_eq_str(js, ktok, "state")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_job_state_enum(tmp, &ack->state)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 2);
        } else if (tok_eq_str(js, ktok, "job_mode")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_mode_enum(tmp, true, &ack->job_mode)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 3);
        } else if (tok_eq_str(js, ktok, "default_mode")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_mode_enum(tmp, false, &ack->default_mode)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen |= (1u << 4);
        }
        cur = skip_token(tokens, num_tokens, cur + 1);
    }

    return (seen == 0x1Fu) ? DISPLAY_PARSE_OK : DISPLAY_PARSE_ERR_MISSING_FIELD;
}

static display_parse_result_t parse_ping_fields(const char *js,
                                                const jsmntok_t *tokens,
                                                int num_tokens,
                                                display_ping_frame_t *ping) {
    bool seen_fw = false;
    int i;
    int cur = 1;

    for (i = 0; i < tokens[0].size; i++) {
        const jsmntok_t *ktok = &tokens[cur];
        const jsmntok_t *vtok = &tokens[cur + 1];

        if (tok_eq_str(js, ktok, "fw")) {
            if (!parse_json_string(js, vtok, ping->fw, sizeof(ping->fw)) || ping->fw[0] == '\0') {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen_fw = true;
        }
        cur = skip_token(tokens, num_tokens, cur + 1);
    }

    return seen_fw ? DISPLAY_PARSE_OK : DISPLAY_PARSE_ERR_MISSING_FIELD;
}

static display_parse_result_t parse_cmd_fields(const char *js,
                                               const jsmntok_t *tokens,
                                               int num_tokens,
                                               display_cmd_frame_t *cmd) {
    bool seen_id = false;
    bool seen_action = false;
    bool seen_mode = false;
    int i;
    int cur = 1;

    cmd->mode = DISPLAY_MODE_NONE;

    for (i = 0; i < tokens[0].size; i++) {
        const jsmntok_t *ktok = &tokens[cur];
        const jsmntok_t *vtok = &tokens[cur + 1];
        char tmp[32];

        if (tok_eq_str(js, ktok, "cmd_id")) {
            if (!parse_json_uint32(js, vtok, &cmd->cmd_id) || cmd->cmd_id == 0u) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen_id = true;
        } else if (tok_eq_str(js, ktok, "action")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_action_enum(tmp, &cmd->action)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen_action = true;
        } else if (tok_eq_str(js, ktok, "mode")) {
            if (!parse_json_string(js, vtok, tmp, sizeof(tmp)) ||
                !parse_mode_enum(tmp, false, &cmd->mode)) {
                return DISPLAY_PARSE_ERR_INVALID_FIELD;
            }
            seen_mode = true;
        }
        cur = skip_token(tokens, num_tokens, cur + 1);
    }

    if (!seen_id || !seen_action) {
        return DISPLAY_PARSE_ERR_MISSING_FIELD;
    }
    if (cmd->action == DISPLAY_ACTION_SET_MODE && !seen_mode) {
        return DISPLAY_PARSE_ERR_MISSING_FIELD;
    }
    return DISPLAY_PARSE_OK;
}

display_parse_result_t display_parse_line(const char *line,
                                          size_t line_len,
                                          display_frame_t *out_frame) {
    jsmn_parser parser;
    jsmntok_t tokens[DISPLAY_JSMN_MAX_TOKENS];
    size_t start = 0;
    size_t end = line_len;
    const char *js;
    size_t js_len;
    int num_tokens;
    int next_idx = 0;
    int i;
    int cur;
    bool seen_v = false;
    bool seen_type = false;
    uint32_t version = 0;
    char type_str[32];
    display_frame_t tmp_frame;
    display_parse_result_t rc;

    if (line == NULL || out_frame == NULL) {
        return DISPLAY_PARSE_ERR_NOT_JSON;
    }
    if (memchr(line, '\0', line_len) != NULL) {
        return DISPLAY_PARSE_ERR_NOT_JSON;
    }

    while (start < end && is_json_ws(line[start])) {
        start++;
    }
    while (end > start && is_json_ws(line[end - 1u])) {
        end--;
    }

    js = line + start;
    js_len = end - start;
    if (js_len < 2u || js[0] != '{' || js[js_len - 1u] != '}') {
        return DISPLAY_PARSE_ERR_NOT_JSON;
    }

    jsmn_init(&parser);
    num_tokens = jsmn_parse(&parser, js, js_len, tokens, DISPLAY_JSMN_MAX_TOKENS);
    if (num_tokens == JSMN_ERROR_NOMEM) {
        return DISPLAY_PARSE_ERR_TOKEN_OVERFLOW;
    }
    if (num_tokens < 1) {
        return DISPLAY_PARSE_ERR_INVALID_JSON;
    }
    if (tokens[0].type != JSMN_OBJECT || tokens[0].start != 0 || tokens[0].end != (int)js_len) {
        return DISPLAY_PARSE_ERR_INVALID_JSON;
    }
    if (!validate_json_tree(js, (int)js_len, tokens, num_tokens, 0, 0, &next_idx) ||
        next_idx != num_tokens) {
        return DISPLAY_PARSE_ERR_INVALID_JSON;
    }

    /* Pass 1: validate common header fields ("type" and "v") */
    type_str[0] = '\0';
    cur = 1;
    for (i = 0; i < tokens[0].size; i++) {
        const jsmntok_t *ktok = &tokens[cur];
        const jsmntok_t *vtok = &tokens[cur + 1];

        if (tok_eq_str(js, ktok, "type")) {
            if (seen_type || !parse_json_string(js, vtok, type_str, sizeof(type_str))) {
                return DISPLAY_PARSE_ERR_MISSING_TYPE;
            }
            seen_type = true;
        } else if (tok_eq_str(js, ktok, "v")) {
            if (seen_v || !parse_json_uint32(js, vtok, &version)) {
                return DISPLAY_PARSE_ERR_BAD_VERSION;
            }
            seen_v = true;
        }
        cur = skip_token(tokens, num_tokens, cur + 1);
    }

    if (!seen_type) {
        return DISPLAY_PARSE_ERR_MISSING_TYPE;
    }
    if (!seen_v || version != (uint32_t)DISPLAY_PROTOCOL_VERSION) {
        return DISPLAY_PARSE_ERR_BAD_VERSION;
    }

    memset(&tmp_frame, 0, sizeof(tmp_frame));
    if (!parse_frame_type_enum(type_str, &tmp_frame.type)) {
        return DISPLAY_PARSE_ERR_UNKNOWN_TYPE;
    }

    /* Pass 2: validate frame-specific fields */
    switch (tmp_frame.type) {
    case DISPLAY_FRAME_HEARTBEAT:
        rc = parse_heartbeat_fields(js, tokens, num_tokens, &tmp_frame.data.heartbeat);
        break;
    case DISPLAY_FRAME_JOB_STATE:
        rc = parse_job_state_fields(js, tokens, num_tokens, &tmp_frame.data.job_state);
        break;
    case DISPLAY_FRAME_STATS:
        rc = parse_stats_fields(js, tokens, num_tokens, &tmp_frame.data.stats);
        break;
    case DISPLAY_FRAME_ACK:
        rc = parse_ack_fields(js, tokens, num_tokens, &tmp_frame.data.ack);
        break;
    case DISPLAY_FRAME_PING:
        rc = parse_ping_fields(js, tokens, num_tokens, &tmp_frame.data.ping);
        break;
    case DISPLAY_FRAME_CMD:
        rc = parse_cmd_fields(js, tokens, num_tokens, &tmp_frame.data.cmd);
        break;
    default:
        rc = DISPLAY_PARSE_ERR_UNKNOWN_TYPE;
        break;
    }

    if (rc == DISPLAY_PARSE_OK) {
        *out_frame = tmp_frame;
    }
    return rc;
}

/* --------------------------------------------------------------------------
 * Display terminal state machine
 * -------------------------------------------------------------------------- */

static void recompute_derived_state(display_state_t *state) {
    if (!state->link_online) {
        state->header_status = DISPLAY_HEADER_OFFLINE;
        state->controls.can_pause = false;
        state->controls.can_resume = false;
        state->controls.can_cancel = false;
        state->controls.can_set_mode = false;
        state->controls.pause_resume_enabled = false;
        state->controls.pause_resume_is_resume = false;
        return;
    }

    if (state->engine_state == DISPLAY_ENGINE_READY) {
        state->header_status = DISPLAY_HEADER_ONLINE_READY;
    } else {
        state->header_status = DISPLAY_HEADER_ONLINE_ENGINE_NOT_READY;
    }

    state->controls.can_set_mode = true;
    switch (state->job_state) {
    case DISPLAY_JOB_RUNNING:
        state->controls.can_pause = true;
        state->controls.can_resume = false;
        state->controls.can_cancel = true;
        break;
    case DISPLAY_JOB_PAUSING:
    case DISPLAY_JOB_PAUSED:
        state->controls.can_pause = false;
        state->controls.can_resume = true;
        state->controls.can_cancel = true;
        break;
    case DISPLAY_JOB_IDLE:
    case DISPLAY_JOB_QUEUED:
    case DISPLAY_JOB_COMPLETED:
    case DISPLAY_JOB_CANCELLED:
    case DISPLAY_JOB_FAILED:
    default:
        state->controls.can_pause = false;
        state->controls.can_resume = false;
        state->controls.can_cancel = false;
        break;
    }

    state->controls.pause_resume_enabled =
        state->controls.can_pause || state->controls.can_resume;
    state->controls.pause_resume_is_resume = state->controls.can_resume;
}

void display_state_init(display_state_t *state) {
    if (state == NULL) {
        return;
    }
    memset(state, 0, sizeof(*state));
    state->next_cmd_id = 1u;
    state->engine_state = DISPLAY_ENGINE_UNKNOWN;
    state->job_state = DISPLAY_JOB_IDLE;
    state->job_mode = DISPLAY_MODE_NONE;
    state->default_mode = DISPLAY_MODE_NONE;
    state->mode_switch_status = DISPLAY_MODE_SWITCH_IDLE;
    recompute_derived_state(state);
}

bool display_state_apply_frame(display_state_t *state,
                               const display_frame_t *frame,
                               uint64_t now_ms) {
    if (state == NULL || frame == NULL) {
        return false;
    }

    switch (frame->type) {
    case DISPLAY_FRAME_HEARTBEAT:
        state->engine_state = frame->data.heartbeat.engine_state;
        if (state->default_mode != frame->data.heartbeat.default_mode) {
            display_state_clear_mode_hint(state);
        }
        state->default_mode = frame->data.heartbeat.default_mode;
        memcpy(state->transport, frame->data.heartbeat.transport, sizeof(state->transport));
        memcpy(state->node_ip, frame->data.heartbeat.node_ip, sizeof(state->node_ip));
        break;

    case DISPLAY_FRAME_JOB_STATE:
        state->job_state = frame->data.job_state.state;
        state->queue_len = frame->data.job_state.queue_len;
        state->seg_done = frame->data.job_state.seg_done;
        state->seg_total = frame->data.job_state.seg_total;
        state->progress_pct = frame->data.job_state.progress_pct;
        state->tok_per_sec_est = frame->data.job_state.tok_per_sec_est;
        state->job_mode = frame->data.job_state.job_mode;
        if (state->default_mode != frame->data.job_state.default_mode) {
            display_state_clear_mode_hint(state);
        }
        state->default_mode = frame->data.job_state.default_mode;
        break;

    case DISPLAY_FRAME_STATS:
        state->has_stats = true;
        state->total_jobs = frame->data.stats.total_jobs;
        state->total_chars = frame->data.stats.total_chars;
        state->avg_tok_per_sec = frame->data.stats.avg_tok_per_sec;
        state->last_duration_s = frame->data.stats.last_duration_s;
        break;

    case DISPLAY_FRAME_ACK:
        state->job_state = frame->data.ack.state;
        state->job_mode = frame->data.ack.job_mode;
        state->default_mode = frame->data.ack.default_mode;
        state->has_ack = true;
        state->last_ack_cmd_id = frame->data.ack.cmd_id;
        state->last_ack_ok = frame->data.ack.ok;

        if (state->pending_cmd_id != 0u && frame->data.ack.cmd_id == state->pending_cmd_id) {
            if (state->pending_cmd_action == DISPLAY_ACTION_SET_MODE) {
                if (frame->data.ack.ok) {
                    state->mode_switch_status = DISPLAY_MODE_SWITCH_CONFIRMED;
                    state->next_job_effective_hint = true;
                    state->mode_hint_set_ms = now_ms;
                } else {
                    state->mode_switch_status = DISPLAY_MODE_SWITCH_REJECTED;
                    state->next_job_effective_hint = false;
                    state->mode_hint_set_ms = 0u;
                }
            }
            state->pending_cmd_id = 0u;
            state->pending_cmd_action = DISPLAY_ACTION_NONE;
        }
        break;

    /* Uplink frames (ping / cmd) are not valid downlink updates for the display terminal */
    case DISPLAY_FRAME_PING:
    case DISPLAY_FRAME_CMD:
    case DISPLAY_FRAME_NONE:
    default:
        return false;
    }

    state->has_rx_frame = true;
    state->last_rx_ms = now_ms;
    state->link_online = true;
    recompute_derived_state(state);
    return true;
}

bool display_state_tick(display_state_t *state, uint64_t now_ms) {
    bool changed = false;

    if (state == NULL) {
        return false;
    }
    if (state->link_online && state->has_rx_frame && now_ms >= state->last_rx_ms) {
        if ((now_ms - state->last_rx_ms) >= (uint64_t)DISPLAY_LINK_TIMEOUT_MS) {
            state->link_online = false;
            recompute_derived_state(state);
            changed = true;
        }
    }
    if (state->next_job_effective_hint && now_ms >= state->mode_hint_set_ms) {
        if ((now_ms - state->mode_hint_set_ms) >= (uint64_t)DISPLAY_MODE_HINT_TIMEOUT_MS) {
            display_state_clear_mode_hint(state);
            changed = true;
        }
    }
    return changed;
}

void display_state_clear_mode_hint(display_state_t *state) {
    if (state == NULL) {
        return;
    }
    state->next_job_effective_hint = false;
    state->mode_hint_set_ms = 0u;
    if (state->mode_switch_status == DISPLAY_MODE_SWITCH_CONFIRMED ||
        state->mode_switch_status == DISPLAY_MODE_SWITCH_REJECTED) {
        state->mode_switch_status = DISPLAY_MODE_SWITCH_IDLE;
    }
}

bool display_state_should_send_ping(const display_state_t *state, uint64_t now_ms) {
    if (state == NULL) {
        return false;
    }
    if (!state->has_sent_ping) {
        return true;
    }
    if (now_ms < state->last_ping_ms) {
        return false;
    }
    return (now_ms - state->last_ping_ms) >= (uint64_t)DISPLAY_PING_INTERVAL_MS;
}

bool display_state_poll_ping(display_state_t *state,
                             uint64_t now_ms,
                             const char *fw_version,
                             char *out_buf,
                             size_t out_cap,
                             size_t *out_len) {
    if (!display_state_should_send_ping(state, now_ms)) {
        return false;
    }
    if (display_encode_ping(fw_version, out_buf, out_cap, out_len) != DISPLAY_ENCODE_OK) {
        return false;
    }
    state->has_sent_ping = true;
    state->last_ping_ms = now_ms;
    return true;
}

display_encode_result_t display_state_encode_cmd(display_state_t *state,
                                                 display_action_t action,
                                                 display_mode_t mode,
                                                 char *out_buf,
                                                 size_t out_cap,
                                                 size_t *out_len,
                                                 uint32_t *out_cmd_id) {
    uint32_t cmd_id;
    display_encode_result_t rc;

    if (state == NULL) {
        return DISPLAY_ENCODE_ERR_INVALID_ARG;
    }
    cmd_id = (state->next_cmd_id == 0u) ? 1u : state->next_cmd_id;
    rc = display_encode_cmd(cmd_id, action, mode, out_buf, out_cap, out_len);
    if (rc != DISPLAY_ENCODE_OK) {
        return rc;
    }

    state->next_cmd_id = (cmd_id == UINT32_MAX) ? 1u : (cmd_id + 1u);
    state->pending_cmd_id = cmd_id;
    state->pending_cmd_action = action;
    if (action == DISPLAY_ACTION_SET_MODE) {
        state->pending_mode = mode;
        state->mode_switch_status = DISPLAY_MODE_SWITCH_PENDING;
        state->next_job_effective_hint = false;
        state->mode_hint_set_ms = 0u;
    }
    if (out_cmd_id != NULL) {
        *out_cmd_id = cmd_id;
    }
    return DISPLAY_ENCODE_OK;
}

/* --------------------------------------------------------------------------
 * Combined byte-stream RX pipeline
 * -------------------------------------------------------------------------- */

typedef struct {
    display_protocol_rx_t *rx;
    display_state_t *state;
    uint64_t now_ms;
    size_t applied_this_call;
} rx_feed_ctx_t;

static void on_rx_line(const char *line, size_t line_len, void *user_ctx) {
    rx_feed_ctx_t *ctx = (rx_feed_ctx_t *)user_ctx;
    display_frame_t frame;
    display_parse_result_t rc = display_parse_line(line, line_len, &frame);

    ctx->rx->last_parse_result = rc;
    if (rc != DISPLAY_PARSE_OK) {
        ctx->rx->rejected_frames++;
        return;
    }

    if (frame.type == DISPLAY_FRAME_PING || frame.type == DISPLAY_FRAME_CMD) {
        ctx->rx->ignored_uplink_frames++;
        return;
    }

    if (display_state_apply_frame(ctx->state, &frame, ctx->now_ms)) {
        ctx->rx->accepted_frames++;
        ctx->applied_this_call++;
    } else {
        ctx->rx->rejected_frames++;
    }
}

void display_protocol_rx_init(display_protocol_rx_t *rx) {
    if (rx == NULL) {
        return;
    }
    memset(rx, 0, sizeof(*rx));
    display_line_reader_init(&rx->reader);
}

size_t display_protocol_rx_feed(display_protocol_rx_t *rx,
                                display_state_t *state,
                                const uint8_t *data,
                                size_t len,
                                uint64_t now_ms) {
    rx_feed_ctx_t ctx;
    if (rx == NULL || state == NULL || data == NULL || len == 0) {
        return 0;
    }
    ctx.rx = rx;
    ctx.state = state;
    ctx.now_ms = now_ms;
    ctx.applied_this_call = 0;

    display_line_reader_feed(&rx->reader, data, len, on_rx_line, &ctx);
    rx->overflow_lines = rx->reader.overflow_count;
    return ctx.applied_this_call;
}

/* --------------------------------------------------------------------------
 * Standalone fixed-buffer JSON-Lines encoders (<= 512 bytes, LF-terminated)
 * -------------------------------------------------------------------------- */

static bool is_safe_json_token_str(const char *s) {
    size_t i;
    if (s == NULL || s[0] == '\0') {
        return false;
    }
    for (i = 0; s[i] != '\0'; i++) {
        unsigned char c = (unsigned char)s[i];
        if (c < 0x20u || c == '\"' || c == '\\') {
            return false;
        }
    }
    return true;
}

display_encode_result_t display_encode_ping(const char *fw_version,
                                            char *out_buf,
                                            size_t out_cap,
                                            size_t *out_len) {
    size_t fw_len;
    int n;

    if (!is_safe_json_token_str(fw_version) || out_buf == NULL || out_cap == 0) {
        return DISPLAY_ENCODE_ERR_INVALID_ARG;
    }

    fw_len = strlen(fw_version);
    if (fw_len >= DISPLAY_TX_FRAME_MAX) {
        return DISPLAY_ENCODE_ERR_TOO_LONG;
    }

    n = snprintf(out_buf, out_cap,
                 "{\"v\":%d,\"type\":\"ping\",\"fw\":\"%s\"}\n",
                 DISPLAY_PROTOCOL_VERSION, fw_version);
    if (n < 0 || (size_t)n > DISPLAY_TX_FRAME_MAX || (size_t)n >= out_cap) {
        out_buf[0] = '\0';
        return DISPLAY_ENCODE_ERR_TOO_LONG;
    }

    if (out_len != NULL) {
        *out_len = (size_t)n;
    }
    return DISPLAY_ENCODE_OK;
}

display_encode_result_t display_encode_cmd(uint32_t cmd_id,
                                           display_action_t action,
                                           display_mode_t mode,
                                           char *out_buf,
                                           size_t out_cap,
                                           size_t *out_len) {
    const char *action_str;
    int n;

    if (cmd_id == 0u || out_buf == NULL || out_cap == 0) {
        return DISPLAY_ENCODE_ERR_INVALID_ARG;
    }

    action_str = display_action_to_str(action);
    if (action_str[0] == '\0') {
        return DISPLAY_ENCODE_ERR_INVALID_ARG;
    }

    if (action == DISPLAY_ACTION_SET_MODE) {
        const char *mode_str = display_mode_to_str(mode);
        if (mode_str[0] == '\0') {
            return DISPLAY_ENCODE_ERR_INVALID_ARG;
        }
        n = snprintf(out_buf, out_cap,
                     "{\"v\":%d,\"type\":\"cmd\",\"cmd_id\":%" PRIu32
                     ",\"action\":\"%s\",\"mode\":\"%s\"}\n",
                     DISPLAY_PROTOCOL_VERSION, cmd_id, action_str, mode_str);
    } else {
        n = snprintf(out_buf, out_cap,
                     "{\"v\":%d,\"type\":\"cmd\",\"cmd_id\":%" PRIu32
                     ",\"action\":\"%s\"}\n",
                     DISPLAY_PROTOCOL_VERSION, cmd_id, action_str);
    }

    if (n < 0 || (size_t)n > DISPLAY_TX_FRAME_MAX || (size_t)n >= out_cap) {
        out_buf[0] = '\0';
        return DISPLAY_ENCODE_ERR_TOO_LONG;
    }

    if (out_len != NULL) {
        *out_len = (size_t)n;
    }
    return DISPLAY_ENCODE_OK;
}

/* --------------------------------------------------------------------------
 * Enum string helpers
 * -------------------------------------------------------------------------- */

const char *display_job_state_to_str(display_job_state_t state) {
    switch (state) {
    case DISPLAY_JOB_IDLE:      return "idle";
    case DISPLAY_JOB_QUEUED:    return "queued";
    case DISPLAY_JOB_RUNNING:   return "running";
    case DISPLAY_JOB_PAUSING:   return "pausing";
    case DISPLAY_JOB_PAUSED:    return "paused";
    case DISPLAY_JOB_COMPLETED: return "completed";
    case DISPLAY_JOB_CANCELLED: return "cancelled";
    case DISPLAY_JOB_FAILED:    return "failed";
    default:                    return "";
    }
}

const char *display_engine_state_to_str(display_engine_state_t state) {
    switch (state) {
    case DISPLAY_ENGINE_READY:   return "ready";
    case DISPLAY_ENGINE_LOADING: return "loading";
    case DISPLAY_ENGINE_ERROR:   return "error";
    case DISPLAY_ENGINE_UNKNOWN:
    default:                     return "";
    }
}

const char *display_mode_to_str(display_mode_t mode) {
    switch (mode) {
    case DISPLAY_MODE_CONSERVATIVE: return "conservative";
    case DISPLAY_MODE_STANDARD:     return "standard";
    case DISPLAY_MODE_DEEP:         return "deep";
    case DISPLAY_MODE_NONE:
    default:                        return "";
    }
}

const char *display_action_to_str(display_action_t action) {
    switch (action) {
    case DISPLAY_ACTION_PAUSE:    return "pause";
    case DISPLAY_ACTION_RESUME:   return "resume";
    case DISPLAY_ACTION_CANCEL:   return "cancel";
    case DISPLAY_ACTION_SET_MODE: return "set_mode";
    case DISPLAY_ACTION_NONE:
    default:                      return "";
    }
}
