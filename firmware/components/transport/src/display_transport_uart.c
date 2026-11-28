#include "display_transport.h"

#ifdef ESP_PLATFORM

#include "driver/uart.h"
#include "esp_err.h"
#include "freertos/FreeRTOS.h"

#include <string.h>

static int uart_transport_open(display_transport_t *self) {
    display_uart_ctx_t *ctx = (display_uart_ctx_t *)self->ctx;
    uart_config_t uart_cfg;
    size_t rx_buf_size;
    size_t tx_buf_size;
    esp_err_t err;

    if (ctx == NULL) {
        return -1;
    }
    if (ctx->is_open) {
        return 0;
    }

    memset(&uart_cfg, 0, sizeof(uart_cfg));
    uart_cfg.baud_rate = (ctx->cfg.baud_rate > 0) ? ctx->cfg.baud_rate : 115200;
    uart_cfg.data_bits = UART_DATA_8_BITS;
    uart_cfg.parity    = UART_PARITY_DISABLE;
    uart_cfg.stop_bits = UART_STOP_BITS_1;
    uart_cfg.flow_ctrl = UART_HW_FLOWCTRL_DISABLE;
    uart_cfg.source_clk = UART_SCLK_DEFAULT;

    rx_buf_size = (ctx->cfg.rx_ring_buf_size >= DISPLAY_TRANSPORT_RING_CAP)
                      ? ctx->cfg.rx_ring_buf_size
                      : DISPLAY_TRANSPORT_RING_CAP;
    tx_buf_size = (ctx->cfg.tx_ring_buf_size >= 512u) ? ctx->cfg.tx_ring_buf_size : 512u;

    err = uart_driver_install((uart_port_t)ctx->cfg.uart_port,
                              (int)rx_buf_size,
                              (int)tx_buf_size,
                              0,
                              NULL,
                              0);
    if (err != ESP_OK) {
        return -1;
    }

    err = uart_param_config((uart_port_t)ctx->cfg.uart_port, &uart_cfg);
    if (err != ESP_OK) {
        uart_driver_delete((uart_port_t)ctx->cfg.uart_port);
        return -1;
    }

    err = uart_set_pin((uart_port_t)ctx->cfg.uart_port,
                       ctx->cfg.tx_gpio,
                       ctx->cfg.rx_gpio,
                       UART_PIN_NO_CHANGE,
                       UART_PIN_NO_CHANGE);
    if (err != ESP_OK) {
        uart_driver_delete((uart_port_t)ctx->cfg.uart_port);
        return -1;
    }

    uart_flush_input((uart_port_t)ctx->cfg.uart_port);
    ctx->is_open = true;
    return 0;
}

static int uart_transport_read(display_transport_t *self,
                               uint8_t *buf,
                               size_t max_len,
                               uint32_t timeout_ms) {
    display_uart_ctx_t *ctx = (display_uart_ctx_t *)self->ctx;
    TickType_t ticks;
    int n;

    if (ctx == NULL || !ctx->is_open) {
        return -1;
    }
    ticks = (timeout_ms == 0u) ? 0 : pdMS_TO_TICKS(timeout_ms);
    n = uart_read_bytes((uart_port_t)ctx->cfg.uart_port, buf, (uint32_t)max_len, ticks);
    return (n < 0) ? -1 : n;
}

static int uart_transport_write(display_transport_t *self,
                                const uint8_t *data,
                                size_t len,
                                uint32_t timeout_ms) {
    display_uart_ctx_t *ctx = (display_uart_ctx_t *)self->ctx;
    int n;
    (void)timeout_ms;

    if (ctx == NULL || !ctx->is_open) {
        return -1;
    }
    n = uart_write_bytes((uart_port_t)ctx->cfg.uart_port, (const char *)data, len);
    return (n < 0) ? -1 : n;
}

static void uart_transport_close(display_transport_t *self) {
    display_uart_ctx_t *ctx = (display_uart_ctx_t *)self->ctx;
    if (ctx != NULL && ctx->is_open) {
        uart_driver_delete((uart_port_t)ctx->cfg.uart_port);
        ctx->is_open = false;
    }
}

static const char *uart_transport_name(const display_transport_t *self) {
    (void)self;
    return "usb_serial";
}

static const display_transport_ops_t s_uart_ops = {
    .open  = uart_transport_open,
    .read  = uart_transport_read,
    .write = uart_transport_write,
    .close = uart_transport_close,
    .name  = uart_transport_name
};

void display_transport_uart_init(display_transport_t *t,
                                 display_uart_ctx_t *ctx,
                                 const display_uart_config_t *cfg) {
    if (t == NULL || ctx == NULL || cfg == NULL) {
        return;
    }
    memset(ctx, 0, sizeof(*ctx));
    ctx->cfg = *cfg;
    t->ops = &s_uart_ops;
    t->ctx = ctx;
}

#endif /* ESP_PLATFORM */
