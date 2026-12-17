#include "telemetry.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

static bool parse_float_c10(const char *json, const char *key, int16_t *out) {
    char pat[24];
    size_t klen = strlen(key);
    if (klen + 4U >= sizeof(pat)) {
        return false;
    }
    pat[0] = '"';
    memcpy(&pat[1], key, klen);
    pat[1 + klen] = '"';
    pat[2 + klen] = ':';
    pat[3 + klen] = '\0';

    const char *p = strstr(json, pat);
    if (p == NULL) {
        return false;
    }
    p += klen + 3U;
    while (*p == ' ') {
        p++;
    }
    int sign = 1;
    if (*p == '-') {
        sign = -1;
        p++;
    }
    int32_t whole = 0;
    while (*p >= '0' && *p <= '9') {
        whole = whole * 10 + (*p - '0');
        p++;
    }
    int32_t frac = 0;
    if (*p == '.') {
        p++;
        if (*p >= '0' && *p <= '9') {
            frac = *p - '0';
        }
    }
    *out = (int16_t)(sign * (whole * 10 + frac));
    return true;
}

static bool parse_int(const char *json, const char *key, int32_t *out) {
    char pat[24];
    size_t klen = strlen(key);
    if (klen + 4U >= sizeof(pat)) {
        return false;
    }
    pat[0] = '"';
    memcpy(&pat[1], key, klen);
    pat[1 + klen] = '"';
    pat[2 + klen] = ':';
    pat[3 + klen] = '\0';

    const char *p = strstr(json, pat);
    if (p == NULL) {
        return false;
    }
    p += klen + 3U;
    while (*p == ' ') {
        p++;
    }
    *out = (int32_t)strtol(p, NULL, 10);
    return true;
}

static bool parse_str(const char *json, const char *key, char *out, size_t max_len) {
    char pat[24];
    size_t klen = strlen(key);
    if (klen + 4U >= sizeof(pat)) {
        return false;
    }
    pat[0] = '"';
    memcpy(&pat[1], key, klen);
    pat[1 + klen] = '"';
    pat[2 + klen] = ':';
    pat[3 + klen] = '\0';

    const char *p = strstr(json, pat);
    if (p == NULL) {
        return false;
    }
    p += klen + 3U;
    while (*p == ' ') {
        p++;
    }
    if (*p != '"') {
        return false;
    }
    p++;
    size_t i = 0;
    while (*p != '\0' && *p != '"' && i + 1U < max_len) {
        out[i++] = *p++;
    }
    out[i] = '\0';
    return true;
}

static bool parse_power_profile(const char *s, power_profile_t *out) {
    if (strcmp(s, "eco") == 0) {
        *out = PWR_ECO;
        return true;
    }
    if (strcmp(s, "balanced") == 0) {
        *out = PWR_BALANCED;
        return true;
    }
    if (strcmp(s, "performance") == 0) {
        *out = PWR_PERFORMANCE;
        return true;
    }
    return false;
}

const char *telemetry_power_name(power_profile_t p) {
    switch (p) {
        case PWR_ECO:         return "eco";
        case PWR_PERFORMANCE: return "performance";
        case PWR_BALANCED:
        default:              return "balanced";
    }
}

void telemetry_init(telemetry_state_t *st) {
    memset(st, 0, sizeof(*st));
    st->ram_tot_mb = 3890;
    st->power_profile = PWR_BALANCED;
    strcpy(st->ip, "--.--.--.--");
}

bool telemetry_feed_line(telemetry_state_t *st, const char *line, uint32_t now_ms) {
    /* 1. Check bidirectional command acknowledgements from RK3576 */
    char ack[20];
    if (parse_str(line, "ack", ack, sizeof(ack))) {
        int32_t ok_v = 0;
        (void)parse_int(line, "ok", &ok_v);
        if (strcmp(ack, "set_power") == 0) {
            char prof[16];
            power_profile_t parsed;
            if (ok_v != 0 && parse_str(line, "profile", prof, sizeof(prof)) &&
                parse_power_profile(prof, &parsed)) {
                st->power_profile = parsed;
            }
            return true;
        }
        if (strcmp(ack, "wipe_history") == 0) {
            int32_t cleared = 0;
            (void)parse_int(line, "cleared", &cleared);
            st->wipe_ack_ok = (ok_v != 0);
            st->wipe_cleared_jobs = (uint16_t)(cleared < 0 ? 0 : cleared);
            st->wipe_banner_until_ms = now_ms + 3000U;
            return true;
        }
        return false;
    }

    /* 2. Standard 1 Hz hardware telemetry frame */
    int16_t soc = 0;
    if (!parse_float_c10(line, "soc", &soc)) {
        return false;
    }

    st->online = true;
    st->last_rx_ms = now_ms;
    st->soc_c10 = soc;
    if (soc > st->max_soc_c10) {
        st->max_soc_c10 = soc;
    }

    (void)parse_float_c10(line, "npu", &st->npu_c10);
    (void)parse_float_c10(line, "a72", &st->a72_c10);

    int32_t v = 0;
    if (parse_int(line, "npu_mhz", &v)) {
        st->npu_mhz = (uint16_t)(v < 0 ? 0 : v);
    }
    if (parse_int(line, "npu_busy", &v)) {
        st->npu_busy = (v != 0);
    }
    if (parse_int(line, "cpu", &v)) {
        if (v < 0) v = 0;
        if (v > 100) v = 100;
        st->cpu_pct = (uint8_t)v;
    }
    if (parse_int(line, "ram_used", &v)) {
        st->ram_used_mb = (uint16_t)(v < 0 ? 0 : v);
    }
    if (parse_int(line, "ram_tot", &v) && v > 0) {
        st->ram_tot_mb = (uint16_t)v;
    }
    if (parse_int(line, "rkllm", &v)) {
        st->rkllm_ok = (v != 0);
    }
    if (parse_int(line, "srv", &v)) {
        st->srv_ok = (v != 0);
    }
    if (parse_int(line, "up", &v) && v >= 0) {
        st->uptime_s = (uint32_t)v;
    }
    if (parse_int(line, "rssi", &v)) {
        st->rssi_dbm = (int16_t)v;
    }
    (void)parse_str(line, "ip", st->ip, sizeof(st->ip));

    char pwr[16];
    power_profile_t parsed_pwr;
    if (parse_str(line, "pwr", pwr, sizeof(pwr)) &&
        parse_power_profile(pwr, &parsed_pwr)) {
        st->power_profile = parsed_pwr;
    }

    if (!st->smooth_inited) {
        st->smooth_soc_c10 = (float)st->soc_c10;
        st->smooth_cpu_pct = (float)st->cpu_pct;
        st->smooth_ram_pct = (st->ram_tot_mb > 0U)
            ? (100.0f * (float)st->ram_used_mb / (float)st->ram_tot_mb)
            : 0.0f;
        st->smooth_inited = true;
    }

    /* Push to 60-sample circular history */
    st->hist_soc[st->hist_head] = st->soc_c10;
    st->hist_npu[st->hist_head] = st->npu_c10;
    st->hist_head = (uint8_t)((st->hist_head + 1U) % TELEM_HISTORY_LEN);
    if (st->hist_count < TELEM_HISTORY_LEN) {
        st->hist_count++;
    }

    return true;
}

bool telemetry_step_smooth(telemetry_state_t *st) {
    if (!st->online || !st->smooth_inited) {
        return false;
    }
    float target_soc = (float)st->soc_c10;
    float target_cpu = (float)st->cpu_pct;
    float target_ram = (st->ram_tot_mb > 0U)
        ? (100.0f * (float)st->ram_used_mb / (float)st->ram_tot_mb)
        : 0.0f;

    float dsoc = target_soc - st->smooth_soc_c10;
    float dcpu = target_cpu - st->smooth_cpu_pct;
    float dram = target_ram - st->smooth_ram_pct;

    if (fabsf(dsoc) < 0.35f && fabsf(dcpu) < 0.35f && fabsf(dram) < 0.35f) {
        st->smooth_soc_c10 = target_soc;
        st->smooth_cpu_pct = target_cpu;
        st->smooth_ram_pct = target_ram;
        return false;
    }

    /* Hardware FPU exponential interpolation (~30 Hz frame tick) */
    st->smooth_soc_c10 += dsoc * 0.22f;
    st->smooth_cpu_pct += dcpu * 0.25f;
    st->smooth_ram_pct += dram * 0.25f;
    return true;
}

bool telemetry_tick_offline(telemetry_state_t *st, uint32_t now_ms) {
    if (st->online && (uint32_t)(now_ms - st->last_rx_ms) > TELEM_OFFLINE_MS) {
        st->online = false;
        st->smooth_inited = false;
        return true;
    }
    return false;
}

void telemetry_reset_max(telemetry_state_t *st) {
    st->max_soc_c10 = st->soc_c10;
}
