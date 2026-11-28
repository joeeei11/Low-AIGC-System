#ifndef DISPLAY_BRIDGE_H
#define DISPLAY_BRIDGE_H

#include "display_protocol.h"
#include "display_transport.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define DISPLAY_BRIDGE_RX_CHUNK_SIZE  128u
#define DISPLAY_BRIDGE_MAX_RX_DRAIN   32u

typedef enum {
    DISPLAY_BRIDGE_OK = 0,
    DISPLAY_BRIDGE_ERR_INVALID_ARG,
    DISPLAY_BRIDGE_ERR_OFFLINE,
    DISPLAY_BRIDGE_ERR_ENCODE,
    DISPLAY_BRIDGE_ERR_TX
} display_bridge_result_t;

typedef struct {
    display_transport_t *transport;
    display_protocol_rx_t rx;
    display_state_t state;
    char fw_version[DISPLAY_FW_MAX];
    char tx_buf[DISPLAY_TX_FRAME_MAX + 1u];

    /* Operational diagnostics (never contains user text) */
    uint32_t tx_ping_count;
    uint32_t tx_cmd_count;
    uint32_t tx_error_count;
    uint32_t rx_error_count;
} display_bridge_t;

void display_bridge_init(display_bridge_t *bridge,
                         display_transport_t *transport,
                         const char *fw_version);

int display_bridge_open(display_bridge_t *bridge);
void display_bridge_close(display_bridge_t *bridge);

/*
 * Single non-blocking/bounded poll step:
 *  1) Emits 2s periodic `ping` frame if due;
 *  2) Drains available RX chunks into `display_protocol_rx_feed`;
 *  3) Evaluates 6s offline timeout via `display_state_tick`.
 * Returns true if `bridge->state` changed and UI should refresh.
 */
bool display_bridge_step(display_bridge_t *bridge, uint64_t now_ms, uint32_t rx_wait_ms);

/*
 * Encodes and transmits a touch command (`pause`/`resume`/`cancel`/`set_mode`)
 * with auto-incrementing `cmd_id >= 1`. Rejects commands while link is offline.
 */
display_bridge_result_t display_bridge_send_cmd(display_bridge_t *bridge,
                                                display_action_t action,
                                                display_mode_t mode,
                                                uint32_t *out_cmd_id);

const display_state_t *display_bridge_state(const display_bridge_t *bridge);
void display_bridge_clear_mode_hint(display_bridge_t *bridge);

#ifdef __cplusplus
}
#endif

#endif /* DISPLAY_BRIDGE_H */
