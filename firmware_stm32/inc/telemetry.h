#ifndef TELEMETRY_H_
#define TELEMETRY_H_

#include <stdbool.h>
#include <stdint.h>

#define TELEM_HISTORY_LEN  60U
#define TELEM_OFFLINE_MS   5000U

typedef enum {
    PWR_ECO = 0,
    PWR_BALANCED = 1,
    PWR_PERFORMANCE = 2,
} power_profile_t;

typedef struct {
    bool     online;
    uint32_t last_rx_ms;

    /* Target temperatures in tenths of degC (e.g. 518 = 51.8 C) */
    int16_t  soc_c10;
    int16_t  npu_c10;
    int16_t  a72_c10;
    int16_t  max_soc_c10;

    /* FPU-smoothed display values for 30 Hz fluid interpolation */
    float    smooth_soc_c10;
    float    smooth_cpu_pct;
    float    smooth_ram_pct;
    bool     smooth_inited;

    /* Compute & memory */
    uint16_t npu_mhz;
    bool     npu_busy;
    uint8_t  cpu_pct;
    uint16_t ram_used_mb;
    uint16_t ram_tot_mb;
    power_profile_t power_profile;

    /* Physical privacy wipe feedback */
    uint16_t wipe_cleared_jobs;
    bool     wipe_ack_ok;
    uint32_t wipe_banner_until_ms;

    /* Services & network */
    bool     rkllm_ok;
    bool     srv_ok;
    uint32_t uptime_s;
    int16_t  rssi_dbm;
    char     ip[20];

    /* 60-second circular history (tenths of degC) */
    int16_t  hist_soc[TELEM_HISTORY_LEN];
    int16_t  hist_npu[TELEM_HISTORY_LEN];
    uint8_t  hist_head;
    uint8_t  hist_count;
} telemetry_state_t;

void telemetry_init(telemetry_state_t *st);
bool telemetry_feed_line(telemetry_state_t *st, const char *line, uint32_t now_ms);
bool telemetry_tick_offline(telemetry_state_t *st, uint32_t now_ms);
bool telemetry_step_smooth(telemetry_state_t *st);
void telemetry_reset_max(telemetry_state_t *st);
const char *telemetry_power_name(power_profile_t p);

#endif /* TELEMETRY_H_ */
