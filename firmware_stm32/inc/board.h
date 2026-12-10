#ifndef BOARD_H_
#define BOARD_H_

#include <stdbool.h>
#include <stdint.h>

void board_init(void);
uint32_t board_millis(void);
void board_delay_ms(uint32_t ms);

/* LED2 on PA8 (active low on GK-407VET6) */
void board_led_set(bool on);
void board_led_toggle(void);

/* KEY K0 on PA0 (active low, pulled up internally) */
bool board_key_pressed(void);

/* LCD backlight PWM on PD12 (TIM4_CH1), 0..100% */
void board_backlight_set(uint8_t pct);
uint8_t board_backlight_get(void);

/* Optional USART1 (PA9/PA10, 115200 8N1) secondary telemetry RX */
int board_uart1_read_byte(uint8_t *out_byte);
void board_uart1_write_str(const char *s);

#endif /* BOARD_H_ */
