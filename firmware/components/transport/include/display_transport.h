#ifndef DISPLAY_TRANSPORT_H
#define DISPLAY_TRANSPORT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Default RX ring capacity matches UART0 2 KB ring buffer budget (spec Sec 14) */
#define DISPLAY_TRANSPORT_RING_CAP  2048u

typedef struct display_transport display_transport_t;

/*
 * Transport-agnostic vtable (ADR-0002):
 * Phase 1 implements UART0 (USB-UART bridge); Phase 2 can add Wi-Fi WebSocket/TCP
 * without modifying display_protocol, display_bridge, or UI components.
 */
typedef struct {
    int (*open)(display_transport_t *self);
    int (*read)(display_transport_t *self, uint8_t *buf, size_t max_len, uint32_t timeout_ms);
    int (*write)(display_transport_t *self, const uint8_t *data, size_t len, uint32_t timeout_ms);
    void (*close)(display_transport_t *self);
    const char *(*name)(const display_transport_t *self);
} display_transport_ops_t;

struct display_transport {
    const display_transport_ops_t *ops;
    void *ctx;
};

/* Null-safe transport dispatch helpers */
int display_transport_open(display_transport_t *t);
int display_transport_read(display_transport_t *t, uint8_t *buf, size_t max_len, uint32_t timeout_ms);
int display_transport_write(display_transport_t *t, const uint8_t *data, size_t len, uint32_t timeout_ms);
void display_transport_close(display_transport_t *t);
const char *display_transport_name(const display_transport_t *t);

/* --------------------------------------------------------------------------
 * Pure-C in-memory loopback transport (zero heap, host GCC testable)
 * -------------------------------------------------------------------------- */

typedef struct {
    uint8_t data[DISPLAY_TRANSPORT_RING_CAP];
    size_t head;
    size_t tail;
    size_t count;
} display_loopback_ring_t;

typedef struct {
    display_loopback_ring_t rx_ring; /* Inference Node -> Display Terminal */
    display_loopback_ring_t tx_ring; /* Display Terminal -> Inference Node */
    bool is_open;
    bool force_read_error;
    bool force_write_error;
    size_t max_read_chunk;           /* 0 = unlimited; >0 simulates partial reads */
} display_loopback_ctx_t;

void display_transport_loopback_init(display_transport_t *t, display_loopback_ctx_t *ctx);
size_t display_loopback_push_rx(display_loopback_ctx_t *ctx, const uint8_t *data, size_t len);
size_t display_loopback_pop_tx(display_loopback_ctx_t *ctx, uint8_t *out, size_t max_len);
size_t display_loopback_rx_available(const display_loopback_ctx_t *ctx);
size_t display_loopback_tx_available(const display_loopback_ctx_t *ctx);

/* --------------------------------------------------------------------------
 * ESP-IDF UART0 transport (115200 8N1, 2048 B RX ring buffer, ESP_PLATFORM)
 * -------------------------------------------------------------------------- */

typedef struct {
    int uart_port;
    int tx_gpio;
    int rx_gpio;
    int baud_rate;
    size_t rx_ring_buf_size;
    size_t tx_ring_buf_size;
} display_uart_config_t;

typedef struct {
    display_uart_config_t cfg;
    bool is_open;
} display_uart_ctx_t;

#ifdef ESP_PLATFORM
void display_transport_uart_init(display_transport_t *t,
                                 display_uart_ctx_t *ctx,
                                 const display_uart_config_t *cfg);
#endif

#ifdef __cplusplus
}
#endif

#endif /* DISPLAY_TRANSPORT_H */
