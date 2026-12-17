#ifndef UI_DASHBOARD_H_
#define UI_DASHBOARD_H_

#include "telemetry.h"

void ui_dashboard_init(void);
void ui_dashboard_render(const telemetry_state_t *st,
                         uint8_t backlight_pct,
                         uint8_t wipe_hold_pct,
                         uint32_t now_ms,
                         bool force_full);

#endif /* UI_DASHBOARD_H_ */
