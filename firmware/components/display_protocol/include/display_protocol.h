#ifndef DISPLAY_PROTOCOL_H
#define DISPLAY_PROTOCOL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Protocol & buffer bounds (see protocol/display-jsonl-v1.md & spec.md Sec 14) */
#define DISPLAY_PROTOCOL_VERSION  1
#define UART_RX_LINE_MAX          1024u
#define DISPLAY_TX_FRAME_MAX      512u
#define DISPLAY_JSMN_MAX_TOKENS   64u
#define DISPLAY_LINK_TIMEOUT_MS       6000u
#define DISPLAY_PING_INTERVAL_MS      2000u
#define DISPLAY_MODE_HINT_TIMEOUT_MS  5000u

#define DISPLAY_TRANSPORT_MAX     32u
#define DISPLAY_NODE_IP_MAX       48u
#define DISPLAY_FW_MAX            32u

typedef enum {
    DISPLAY_FRAME_NONE = 0,
    /* Downlink: Inference Node -> Display Terminal */
    DISPLAY_FRAME_HEARTBEAT,
    DISPLAY_FRAME_JOB_STATE,
    DISPLAY_FRAME_STATS,
    DISPLAY_FRAME_ACK,
    /* Uplink: Display Terminal -> Inference Node */
    DISPLAY_FRAME_PING,
    DISPLAY_FRAME_CMD
} display_frame_type_t;

typedef enum {
    DISPLAY_JOB_IDLE = 0,
    DISPLAY_JOB_QUEUED,
    DISPLAY_JOB_RUNNING,
    DISPLAY_JOB_PAUSING,
    DISPLAY_JOB_PAUSED,
    DISPLAY_JOB_COMPLETED,
    DISPLAY_JOB_CANCELLED,
    DISPLAY_JOB_FAILED
} display_job_state_t;

typedef enum {
    DISPLAY_ENGINE_UNKNOWN = 0,
    DISPLAY_ENGINE_READY,
    DISPLAY_ENGINE_LOADING,
    DISPLAY_ENGINE_ERROR
} display_engine_state_t;

typedef enum {
    DISPLAY_MODE_NONE = 0,
    DISPLAY_MODE_CONSERVATIVE,
    DISPLAY_MODE_STANDARD,
    DISPLAY_MODE_DEEP
} display_mode_t;

typedef enum {
    DISPLAY_ACTION_NONE = 0,
    DISPLAY_ACTION_PAUSE,
    DISPLAY_ACTION_RESUME,
    DISPLAY_ACTION_CANCEL,
    DISPLAY_ACTION_SET_MODE
} display_action_t;

typedef enum {
    DISPLAY_HEADER_OFFLINE = 0,
    DISPLAY_HEADER_ONLINE_READY,
    DISPLAY_HEADER_ONLINE_ENGINE_NOT_READY
} display_header_status_t;

typedef enum {
    DISPLAY_MODE_SWITCH_IDLE = 0,
    DISPLAY_MODE_SWITCH_PENDING,
    DISPLAY_MODE_SWITCH_CONFIRMED,
    DISPLAY_MODE_SWITCH_REJECTED
} display_mode_switch_status_t;

typedef enum {
    DISPLAY_PARSE_OK = 0,
    DISPLAY_PARSE_ERR_NOT_JSON,
    DISPLAY_PARSE_ERR_INVALID_JSON,
    DISPLAY_PARSE_ERR_TOKEN_OVERFLOW,
    DISPLAY_PARSE_ERR_BAD_VERSION,
    DISPLAY_PARSE_ERR_MISSING_TYPE,
    DISPLAY_PARSE_ERR_UNKNOWN_TYPE,
    DISPLAY_PARSE_ERR_INVALID_FIELD,
    DISPLAY_PARSE_ERR_MISSING_FIELD
} display_parse_result_t;

typedef enum {
    DISPLAY_ENCODE_OK = 0,
    DISPLAY_ENCODE_ERR_INVALID_ARG,
    DISPLAY_ENCODE_ERR_TOO_LONG
} display_encode_result_t;

typedef struct {
    display_engine_state_t engine_state;
    display_mode_t default_mode;
    char transport[DISPLAY_TRANSPORT_MAX];
    char node_ip[DISPLAY_NODE_IP_MAX];
} display_heartbeat_t;

typedef struct {
    display_job_state_t state;
    uint32_t queue_len;
    uint32_t seg_done;
    uint32_t seg_total;
    uint8_t progress_pct;
    float tok_per_sec_est;
    display_mode_t job_mode;
    display_mode_t default_mode;
} display_job_state_frame_t;

typedef struct {
    uint32_t total_jobs;
    uint64_t total_chars;
    float avg_tok_per_sec;
    float last_duration_s;
} display_stats_frame_t;

typedef struct {
    uint32_t cmd_id;
    bool ok;
    display_job_state_t state;
    display_mode_t job_mode;
    display_mode_t default_mode;
} display_ack_frame_t;

typedef struct {
    char fw[DISPLAY_FW_MAX];
} display_ping_frame_t;

typedef struct {
    uint32_t cmd_id;
    display_action_t action;
    display_mode_t mode;
} display_cmd_frame_t;

typedef struct {
    display_frame_type_t type;
    union {
        display_heartbeat_t heartbeat;
        display_job_state_frame_t job_state;
        display_stats_frame_t stats;
        display_ack_frame_t ack;
        display_ping_frame_t ping;
        display_cmd_frame_t cmd;
    } data;
} display_frame_t;

typedef void (*display_line_cb_t)(const char *line, size_t line_len, void *user_ctx);

typedef struct {
    char buf[UART_RX_LINE_MAX + 1u];
    size_t len;
    bool discarding_overflow;
    uint32_t overflow_count;
} display_line_reader_t;

typedef struct {
    bool can_pause;
    bool can_resume;
    bool can_cancel;
    bool can_set_mode;
    bool pause_resume_enabled;
    bool pause_resume_is_resume;
} display_controls_t;

typedef struct {
    /* Link & engine status (strictly separated) */
    bool link_online;
    bool has_rx_frame;
    uint64_t last_rx_ms;
    display_engine_state_t engine_state;
    display_header_status_t header_status;

    /* Page 1: Main status page */
    display_job_state_t job_state;
    display_mode_t job_mode;
    uint32_t seg_done;
    uint32_t seg_total;
    uint8_t progress_pct;
    uint32_t queue_len;
    float tok_per_sec_est;
    display_controls_t controls;

    /* Page 2: History stats page */
    bool has_stats;
    uint32_t total_jobs;
    uint64_t total_chars;
    float avg_tok_per_sec;
    float last_duration_s;

    /* Page 3: Settings & mode page */
    display_mode_t default_mode;
    char node_ip[DISPLAY_NODE_IP_MAX];
    char transport[DISPLAY_TRANSPORT_MAX];
    display_mode_switch_status_t mode_switch_status;
    display_mode_t pending_mode;
    bool next_job_effective_hint;
    uint64_t mode_hint_set_ms;

    /* Command, ACK, and periodic ping tracking */
    uint32_t next_cmd_id;
    uint32_t pending_cmd_id;
    display_action_t pending_cmd_action;
    bool has_ack;
    uint32_t last_ack_cmd_id;
    bool last_ack_ok;
    bool has_sent_ping;
    uint64_t last_ping_ms;
} display_state_t;

typedef struct {
    display_line_reader_t reader;
    uint32_t accepted_frames;
    uint32_t rejected_frames;
    uint32_t ignored_uplink_frames;
    uint32_t overflow_lines;
    display_parse_result_t last_parse_result;
} display_protocol_rx_t;

/* Line receiver (zero dynamic allocation, fixed UART_RX_LINE_MAX buffer) */
void display_line_reader_init(display_line_reader_t *reader);
void display_line_reader_feed(display_line_reader_t *reader,
                              const uint8_t *data,
                              size_t len,
                              display_line_cb_t on_line,
                              void *user_ctx);
void display_line_reader_flush(display_line_reader_t *reader,
                               display_line_cb_t on_line,
                               void *user_ctx);

/* Strict JSON-Lines v1 frame parser (jsmn static token array) */
display_parse_result_t display_parse_line(const char *line,
                                          size_t line_len,
                                          display_frame_t *out_frame);

/* Display terminal state machine */
void display_state_init(display_state_t *state);
bool display_state_apply_frame(display_state_t *state,
                               const display_frame_t *frame,
                               uint64_t now_ms);
bool display_state_tick(display_state_t *state, uint64_t now_ms);
void display_state_clear_mode_hint(display_state_t *state);

/* Periodic 2s ping scheduler & stateful cmd encoder (auto-incrementing cmd_id >= 1) */
bool display_state_should_send_ping(const display_state_t *state, uint64_t now_ms);
bool display_state_poll_ping(display_state_t *state,
                             uint64_t now_ms,
                             const char *fw_version,
                             char *out_buf,
                             size_t out_cap,
                             size_t *out_len);
display_encode_result_t display_state_encode_cmd(display_state_t *state,
                                                 display_action_t action,
                                                 display_mode_t mode,
                                                 char *out_buf,
                                                 size_t out_cap,
                                                 size_t *out_len,
                                                 uint32_t *out_cmd_id);

/* Combined byte-stream RX pipeline -> line reader -> parser -> state */
void display_protocol_rx_init(display_protocol_rx_t *rx);
size_t display_protocol_rx_feed(display_protocol_rx_t *rx,
                                display_state_t *state,
                                const uint8_t *data,
                                size_t len,
                                uint64_t now_ms);

/* Standalone fixed-buffer JSON-Lines encoders (<= 512 bytes, LF-terminated) */
display_encode_result_t display_encode_ping(const char *fw_version,
                                            char *out_buf,
                                            size_t out_cap,
                                            size_t *out_len);
display_encode_result_t display_encode_cmd(uint32_t cmd_id,
                                           display_action_t action,
                                           display_mode_t mode,
                                           char *out_buf,
                                           size_t out_cap,
                                           size_t *out_len);

/* Enum string helpers */
const char *display_job_state_to_str(display_job_state_t state);
const char *display_engine_state_to_str(display_engine_state_t state);
const char *display_mode_to_str(display_mode_t mode);
const char *display_action_to_str(display_action_t action);

#ifdef __cplusplus
}
#endif

#endif /* DISPLAY_PROTOCOL_H */
