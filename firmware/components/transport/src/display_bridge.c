#include "display_bridge.h"

#include <stdio.h>
#include <string.h>

static bool transport_write_all(display_transport_t *transport,
                                const uint8_t *data,
                                size_t len,
                                uint32_t timeout_ms) {
    size_t sent = 0u;
    unsigned int attempts = 0u;

    while (sent < len && attempts < 8u) {
        int n = display_transport_write(transport, data + sent, len - sent, timeout_ms);
        if (n <= 0) {
            return false;
        }
        sent += (size_t)n;
        attempts++;
    }
    return sent == len;
}

void display_bridge_init(display_bridge_t *bridge,
                         display_transport_t *transport,
                         const char *fw_version) {
    if (bridge == NULL) {
        return;
    }
    memset(bridge, 0, sizeof(*bridge));
    bridge->transport = transport;
    display_protocol_rx_init(&bridge->rx);
    display_state_init(&bridge->state);

    if (fw_version != NULL && fw_version[0] != '\0') {
        snprintf(bridge->fw_version, sizeof(bridge->fw_version), "%s", fw_version);
    } else {
        snprintf(bridge->fw_version, sizeof(bridge->fw_version), "0.1.0");
    }
}

int display_bridge_open(display_bridge_t *bridge) {
    if (bridge == NULL || bridge->transport == NULL) {
        return -1;
    }
    return display_transport_open(bridge->transport);
}

void display_bridge_close(display_bridge_t *bridge) {
    if (bridge != NULL && bridge->transport != NULL) {
        display_transport_close(bridge->transport);
    }
}

bool display_bridge_step(display_bridge_t *bridge, uint64_t now_ms, uint32_t rx_wait_ms) {
    char tx_buf[DISPLAY_TX_FRAME_MAX + 1u];
    uint8_t rx_chunk[DISPLAY_BRIDGE_RX_CHUNK_SIZE];
    size_t tx_len = 0u;
    bool state_changed = false;
    unsigned int drain_iter;

    if (bridge == NULL || bridge->transport == NULL) {
        return false;
    }

    /* 1. Periodic 2s ping frame (also drives passive auto-discovery on node) */
    if (display_state_poll_ping(&bridge->state,
                                now_ms,
                                bridge->fw_version,
                                tx_buf,
                                sizeof(tx_buf),
                                &tx_len)) {
        if (transport_write_all(bridge->transport, (const uint8_t *)tx_buf, tx_len, 50u)) {
            bridge->tx_ping_count++;
        } else {
            bridge->tx_error_count++;
        }
    }

    /* 2. Drain RX stream in bounded chunks into static-buffer protocol parser */
    for (drain_iter = 0u; drain_iter < DISPLAY_BRIDGE_MAX_RX_DRAIN; drain_iter++) {
        uint32_t wait = (drain_iter == 0u) ? rx_wait_ms : 0u;
        int n = display_transport_read(bridge->transport, rx_chunk, sizeof(rx_chunk), wait);
        if (n < 0) {
            bridge->rx_error_count++;
            break;
        }
        if (n == 0) {
            break;
        }
        if (display_protocol_rx_feed(&bridge->rx, &bridge->state, rx_chunk, (size_t)n, now_ms) > 0u) {
            state_changed = true;
        }
    }

    /* 3. Evaluate 6s offline link timeout */
    if (display_state_tick(&bridge->state, now_ms)) {
        state_changed = true;
    }

    return state_changed;
}

display_bridge_result_t display_bridge_send_cmd(display_bridge_t *bridge,
                                                display_action_t action,
                                                display_mode_t mode,
                                                uint32_t *out_cmd_id) {
    char tx_buf[DISPLAY_TX_FRAME_MAX + 1u];
    size_t tx_len = 0u;
    uint32_t cmd_id = 0u;
    display_state_t rollback_state;
    display_encode_result_t enc_rc;

    if (bridge == NULL || bridge->transport == NULL) {
        return DISPLAY_BRIDGE_ERR_INVALID_ARG;
    }
    if (!bridge->state.link_online) {
        return DISPLAY_BRIDGE_ERR_OFFLINE;
    }

    /* Keep rollback copy so failed TX never leaves dangling pending state */
    rollback_state = bridge->state;
    enc_rc = display_state_encode_cmd(&bridge->state,
                                      action,
                                      mode,
                                      tx_buf,
                                      sizeof(tx_buf),
                                      &tx_len,
                                      &cmd_id);
    if (enc_rc != DISPLAY_ENCODE_OK) {
        bridge->state = rollback_state;
        return DISPLAY_BRIDGE_ERR_ENCODE;
    }

    if (!transport_write_all(bridge->transport, (const uint8_t *)tx_buf, tx_len, 100u)) {
        bridge->state = rollback_state;
        bridge->tx_error_count++;
        return DISPLAY_BRIDGE_ERR_TX;
    }

    bridge->tx_cmd_count++;
    if (out_cmd_id != NULL) {
        *out_cmd_id = cmd_id;
    }
    return DISPLAY_BRIDGE_OK;
}

const display_state_t *display_bridge_state(const display_bridge_t *bridge) {
    return (bridge != NULL) ? &bridge->state : NULL;
}

void display_bridge_clear_mode_hint(display_bridge_t *bridge) {
    if (bridge != NULL) {
        display_state_clear_mode_hint(&bridge->state);
    }
}
