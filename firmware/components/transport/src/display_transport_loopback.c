#include "display_transport.h"

#include <string.h>

static size_t ring_write(display_loopback_ring_t *r, const uint8_t *src, size_t len) {
    size_t written = 0u;
    if (r == NULL || src == NULL || len == 0u) {
        return 0u;
    }
    while (written < len && r->count < DISPLAY_TRANSPORT_RING_CAP) {
        r->data[r->tail] = src[written++];
        r->tail = (r->tail + 1u) % DISPLAY_TRANSPORT_RING_CAP;
        r->count++;
    }
    return written;
}

static size_t ring_read(display_loopback_ring_t *r, uint8_t *dst, size_t max_len) {
    size_t read_n = 0u;
    if (r == NULL || dst == NULL || max_len == 0u) {
        return 0u;
    }
    while (read_n < max_len && r->count > 0u) {
        dst[read_n++] = r->data[r->head];
        r->head = (r->head + 1u) % DISPLAY_TRANSPORT_RING_CAP;
        r->count--;
    }
    return read_n;
}

static int loopback_open(display_transport_t *self) {
    display_loopback_ctx_t *ctx = (display_loopback_ctx_t *)self->ctx;
    if (ctx == NULL) {
        return -1;
    }
    ctx->is_open = true;
    return 0;
}

static int loopback_read(display_transport_t *self, uint8_t *buf, size_t max_len, uint32_t timeout_ms) {
    display_loopback_ctx_t *ctx = (display_loopback_ctx_t *)self->ctx;
    size_t limit = max_len;
    (void)timeout_ms;

    if (ctx == NULL || !ctx->is_open || ctx->force_read_error) {
        return -1;
    }
    if (ctx->max_read_chunk > 0u && limit > ctx->max_read_chunk) {
        limit = ctx->max_read_chunk;
    }
    return (int)ring_read(&ctx->rx_ring, buf, limit);
}

static int loopback_write(display_transport_t *self, const uint8_t *data, size_t len, uint32_t timeout_ms) {
    display_loopback_ctx_t *ctx = (display_loopback_ctx_t *)self->ctx;
    (void)timeout_ms;

    if (ctx == NULL || !ctx->is_open || ctx->force_write_error) {
        return -1;
    }
    return (int)ring_write(&ctx->tx_ring, data, len);
}

static void loopback_close(display_transport_t *self) {
    display_loopback_ctx_t *ctx = (display_loopback_ctx_t *)self->ctx;
    if (ctx != NULL) {
        ctx->is_open = false;
    }
}

static const char *loopback_name(const display_transport_t *self) {
    (void)self;
    return "loopback";
}

static const display_transport_ops_t s_loopback_ops = {
    .open  = loopback_open,
    .read  = loopback_read,
    .write = loopback_write,
    .close = loopback_close,
    .name  = loopback_name
};

void display_transport_loopback_init(display_transport_t *t, display_loopback_ctx_t *ctx) {
    if (t == NULL || ctx == NULL) {
        return;
    }
    memset(ctx, 0, sizeof(*ctx));
    t->ops = &s_loopback_ops;
    t->ctx = ctx;
}

size_t display_loopback_push_rx(display_loopback_ctx_t *ctx, const uint8_t *data, size_t len) {
    if (ctx == NULL) {
        return 0u;
    }
    return ring_write(&ctx->rx_ring, data, len);
}

size_t display_loopback_pop_tx(display_loopback_ctx_t *ctx, uint8_t *out, size_t max_len) {
    if (ctx == NULL) {
        return 0u;
    }
    return ring_read(&ctx->tx_ring, out, max_len);
}

size_t display_loopback_rx_available(const display_loopback_ctx_t *ctx) {
    return (ctx != NULL) ? ctx->rx_ring.count : 0u;
}

size_t display_loopback_tx_available(const display_loopback_ctx_t *ctx) {
    return (ctx != NULL) ? ctx->tx_ring.count : 0u;
}
