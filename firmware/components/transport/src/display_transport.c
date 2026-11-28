#include "display_transport.h"

int display_transport_open(display_transport_t *t) {
    if (t == NULL || t->ops == NULL || t->ops->open == NULL) {
        return -1;
    }
    return t->ops->open(t);
}

int display_transport_read(display_transport_t *t, uint8_t *buf, size_t max_len, uint32_t timeout_ms) {
    if (t == NULL || t->ops == NULL || t->ops->read == NULL || buf == NULL || max_len == 0u) {
        return -1;
    }
    return t->ops->read(t, buf, max_len, timeout_ms);
}

int display_transport_write(display_transport_t *t, const uint8_t *data, size_t len, uint32_t timeout_ms) {
    if (t == NULL || t->ops == NULL || t->ops->write == NULL || data == NULL || len == 0u) {
        return -1;
    }
    return t->ops->write(t, data, len, timeout_ms);
}

void display_transport_close(display_transport_t *t) {
    if (t != NULL && t->ops != NULL && t->ops->close != NULL) {
        t->ops->close(t);
    }
}

const char *display_transport_name(const display_transport_t *t) {
    if (t == NULL || t->ops == NULL || t->ops->name == NULL) {
        return "unknown";
    }
    return t->ops->name(t);
}
