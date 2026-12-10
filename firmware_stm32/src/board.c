#include "board.h"
#include "stm32f407xx.h"
#include "tusb.h"

/* SystemCoreClock variable required by CMSIS / TinyUSB */
uint32_t SystemCoreClock = 168000000U;

static volatile uint32_t s_millis = 0;
static uint8_t s_backlight_pct = 100;

/* Lock-free ring buffer for USART1 RX (PA10) */
#define UART1_RX_BUF_SIZE 512U
static volatile uint8_t s_uart1_rx[UART1_RX_BUF_SIZE];
static volatile uint16_t s_uart1_head = 0;
static volatile uint16_t s_uart1_tail = 0;

void SysTick_Handler(void) {
    s_millis++;
}

void OTG_FS_IRQHandler(void) {
    tud_int_handler(0);
}

void USART1_IRQHandler(void) {
    if (USART1->SR & USART_SR_RXNE) {
        uint8_t b = (uint8_t)(USART1->DR & 0xFFU);
        uint16_t next = (uint16_t)((s_uart1_head + 1U) % UART1_RX_BUF_SIZE);
        if (next != s_uart1_tail) {
            s_uart1_rx[s_uart1_head] = b;
            s_uart1_head = next;
        }
    }
    if (USART1->SR & USART_SR_ORE) {
        (void)USART1->DR;
    }
}

static void clock_init_168mhz(void) {
    /* Enable FPU (CP10, CP11 full access) */
    SCB->CPACR |= (3UL << (10U * 2U)) | (3UL << (11U * 2U));

    /* Power clock & voltage scale 1 (for 168 MHz) */
    RCC->APB1ENR |= RCC_APB1ENR_PWREN;
    PWR->CR |= PWR_CR_VOS;

    /* Enable HSE (8 MHz crystal X1 on GK-407VET6) */
    RCC->CR |= RCC_CR_HSEON;
    while ((RCC->CR & RCC_CR_HSERDY) == 0U) {
    }

    /* Flash 5 wait states + prefetch + I/D cache */
    FLASH->ACR = FLASH_ACR_ICEN | FLASH_ACR_DCEN | FLASH_ACR_PRFTEN | FLASH_ACR_LATENCY_5WS;

    /* Bus prescalers: HCLK=168MHz, APB2=84MHz (/2), APB1=42MHz (/4) */
    RCC->CFGR |= RCC_CFGR_HPRE_DIV1 | RCC_CFGR_PPRE2_DIV2 | RCC_CFGR_PPRE1_DIV4;

    /* PLL: HSE(8MHz) / PLLM(8) * PLLN(336) / PLLP(2) = 168 MHz; USB = 336 / PLLQ(7) = 48 MHz */
    RCC->PLLCFGR = (8U << RCC_PLLCFGR_PLLM_Pos)
                 | (336U << RCC_PLLCFGR_PLLN_Pos)
                 | (0U << RCC_PLLCFGR_PLLP_Pos)      /* 00 = /2 */
                 | RCC_PLLCFGR_PLLSRC_HSE
                 | (7U << RCC_PLLCFGR_PLLQ_Pos);

    RCC->CR |= RCC_CR_PLLON;
    while ((RCC->CR & RCC_CR_PLLRDY) == 0U) {
    }

    /* Switch SYSCLK to PLL */
    RCC->CFGR = (RCC->CFGR & ~RCC_CFGR_SW) | RCC_CFGR_SW_PLL;
    while ((RCC->CFGR & RCC_CFGR_SWS) != RCC_CFGR_SWS_PLL) {
    }

    SystemCoreClock = 168000000U;
}

static void gpio_led_key_init(void) {
    RCC->AHB1ENR |= RCC_AHB1ENR_GPIOAEN | RCC_AHB1ENR_GPIODEN | RCC_AHB1ENR_GPIOEEN;

    /* PA8: LED2 output push-pull, initially OFF (high) */
    GPIOA->MODER = (GPIOA->MODER & ~(3U << (8U * 2U))) | (1U << (8U * 2U));
    GPIOA->OTYPER &= ~(1U << 8U);
    GPIOA->BSRR = (1U << 8U);

    /* PA0: KEY K0 input with internal pull-up */
    GPIOA->MODER &= ~(3U << (0U * 2U));
    GPIOA->PUPDR = (GPIOA->PUPDR & ~(3U << (0U * 2U))) | (1U << (0U * 2U));
}

static void backlight_pwm_init(void) {
    /* PD12 = TIM4_CH1 (AF2) */
    RCC->AHB1ENR |= RCC_AHB1ENR_GPIODEN;
    RCC->APB1ENR |= RCC_APB1ENR_TIM4EN;

    GPIOD->MODER = (GPIOD->MODER & ~(3U << (12U * 2U))) | (2U << (12U * 2U));
    GPIOD->OSPEEDR |= (2U << (12U * 2U));
    GPIOD->AFR[1] = (GPIOD->AFR[1] & ~(0xFU << ((12U - 8U) * 4U))) | (2U << ((12U - 8U) * 4U));

    /* TIM4 clock = 84 MHz (APB1 timer x2): PSC=41 -> 2 MHz, ARR=99 -> 20 kHz PWM */
    TIM4->PSC = 41U;
    TIM4->ARR = 99U;
    TIM4->CCR1 = 100U;
    TIM4->CCMR1 = (6U << TIM_CCMR1_OC1M_Pos) | TIM_CCMR1_OC1PE;
    TIM4->CCER = TIM_CCER_CC1E;
    TIM4->CR1 = TIM_CR1_ARPE | TIM_CR1_CEN;
    TIM4->EGR = TIM_EGR_UG;
    s_backlight_pct = 100U;
}

static void usb_fs_gpio_init(void) {
    RCC->AHB1ENR |= RCC_AHB1ENR_GPIOAEN;
    RCC->AHB2ENR |= RCC_AHB2ENR_OTGFSEN;

    /* PA11 (DM), PA12 (DP) -> AF10, Very High Speed */
    GPIOA->MODER = (GPIOA->MODER & ~((3U << 22U) | (3U << 24U))) | ((2U << 22U) | (2U << 24U));
    GPIOA->OSPEEDR |= (3U << 22U) | (3U << 24U);
    GPIOA->AFR[1] = (GPIOA->AFR[1] & ~((0xFU << 12U) | (0xFU << 16U))) | ((10U << 12U) | (10U << 16U));

    /* GK-407VET6 does NOT wire PA9 to USB VBUS -> disable VBUS sensing! */
    USB_OTG_FS->GCCFG |= USB_OTG_GCCFG_NOVBUSSENS;
    USB_OTG_FS->GCCFG &= ~(USB_OTG_GCCFG_VBUSBSEN | USB_OTG_GCCFG_VBUSASEN);

    NVIC_SetPriority(OTG_FS_IRQn, 2);
}

static void uart1_init_115200(void) {
    RCC->AHB1ENR |= RCC_AHB1ENR_GPIOAEN;
    RCC->APB2ENR |= RCC_APB2ENR_USART1EN;

    /* PA9 (TX), PA10 (RX) -> AF7 */
    GPIOA->MODER = (GPIOA->MODER & ~((3U << 18U) | (3U << 20U))) | ((2U << 18U) | (2U << 20U));
    GPIOA->OSPEEDR |= (2U << 18U) | (2U << 20U);
    GPIOA->PUPDR = (GPIOA->PUPDR & ~(3U << 20U)) | (1U << 20U); /* RX pull-up */
    GPIOA->AFR[1] = (GPIOA->AFR[1] & ~((0xFU << 4U) | (0xFU << 8U))) | ((7U << 4U) | (7U << 8U));

    /* APB2 = 84 MHz -> 84,000,000 / 115,200 = 729.17 -> BRR = 729 */
    USART1->BRR = 729U;
    USART1->CR1 = USART_CR1_UE | USART_CR1_TE | USART_CR1_RE | USART_CR1_RXNEIE;

    NVIC_SetPriority(USART1_IRQn, 3);
    NVIC_EnableIRQ(USART1_IRQn);
}

void board_init(void) {
    clock_init_168mhz();
    SysTick_Config(SystemCoreClock / 1000U);
    gpio_led_key_init();
    backlight_pwm_init();
    usb_fs_gpio_init();
    uart1_init_115200();
}

uint32_t board_millis(void) {
    return s_millis;
}

void board_delay_ms(uint32_t ms) {
    uint32_t start = s_millis;
    while ((uint32_t)(s_millis - start) < ms) {
    }
}

void board_led_set(bool on) {
    if (on) {
        GPIOA->BSRR = (1U << (8U + 16U)); /* PA8 low = ON */
    } else {
        GPIOA->BSRR = (1U << 8U);         /* PA8 high = OFF */
    }
}

void board_led_toggle(void) {
    GPIOA->ODR ^= (1U << 8U);
}

bool board_key_pressed(void) {
    return (GPIOA->IDR & (1U << 0U)) == 0U;
}

void board_backlight_set(uint8_t pct) {
    if (pct > 100U) {
        pct = 100U;
    }
    s_backlight_pct = pct;
    TIM4->CCR1 = pct;
}

uint8_t board_backlight_get(void) {
    return s_backlight_pct;
}

int board_uart1_read_byte(uint8_t *out_byte) {
    if (s_uart1_head == s_uart1_tail) {
        return 0;
    }
    *out_byte = s_uart1_rx[s_uart1_tail];
    s_uart1_tail = (uint16_t)((s_uart1_tail + 1U) % UART1_RX_BUF_SIZE);
    return 1;
}

void board_uart1_write_str(const char *s) {
    while (*s != '\0') {
        while ((USART1->SR & USART_SR_TXE) == 0U) {
        }
        USART1->DR = (uint8_t)(*s++);
    }
}

/* Minimal SystemInit called by startup_stm32f407xx.s before main() */
void SystemInit(void) {
    SCB->CPACR |= (3UL << (10U * 2U)) | (3UL << (11U * 2U));
    SCB->VTOR = FLASH_BASE;
}
