#include "szpi_board.h"

#ifdef ESP_PLATFORM

#include "driver/gpio.h"
#include "driver/i2c.h"
#include "driver/ledc.h"
#include "driver/spi_master.h"
#include "esp_heap_caps.h"
#include "esp_lcd_panel_io.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_panel_vendor.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "sdkconfig.h"

#include <string.h>

static const char *TAG = "szpi_board";

/* PCA9557 IO Expander registers (0x19 on SZPI ESP32-C3) */
#define PCA9557_REG_OUTPUT   0x01u
#define PCA9557_REG_POLARITY 0x02u
#define PCA9557_REG_CONFIG   0x03u

#define PCA9557_BIT_LCD_CS   (1u << 0) /* Active low: 0 = LCD selected */
#define PCA9557_BIT_PA_EN    (1u << 1) /* Audio PA enable: 0 = off */
#define PCA9557_BIT_DVP_PWDN (1u << 2) /* Camera power down: 1 = off */

/* FT6336 capacitive touch registers (0x38 on SZPI ESP32-C3) */
#define FT6336_REG_TD_STATUS 0x02u

/* LEDC backlight PWM configuration */
#define SZPI_BL_LEDC_TIMER   LEDC_TIMER_0
#define SZPI_BL_LEDC_MODE    LEDC_LOW_SPEED_MODE
#define SZPI_BL_LEDC_CHANNEL LEDC_CHANNEL_0
#define SZPI_BL_LEDC_RES     LEDC_TIMER_10_BIT
#define SZPI_BL_MAX_DUTY     ((1u << 10) - 1u)

#define SZPI_LVGL_TICK_MS    2u

static esp_lcd_panel_handle_t s_panel_handle = NULL;
static lv_disp_draw_buf_t s_lvgl_draw_buf;
static lv_disp_drv_t s_lvgl_disp_drv;
static lv_indev_drv_t s_lvgl_indev_drv;
static esp_timer_handle_t s_lvgl_tick_timer = NULL;

static esp_err_t pca9557_write_reg(uint8_t reg, uint8_t val) {
    uint8_t data[2] = {reg, val};
    return i2c_master_write_to_device((i2c_port_t)CONFIG_SZPI_I2C_PORT,
                                      (uint8_t)CONFIG_SZPI_PCA9557_I2C_ADDR,
                                      data,
                                      sizeof(data),
                                      pdMS_TO_TICKS(50));
}

static esp_err_t szpi_i2c_and_pca9557_init(void) {
    i2c_config_t i2c_cfg;
    esp_err_t err;

    memset(&i2c_cfg, 0, sizeof(i2c_cfg));
    i2c_cfg.mode = I2C_MODE_MASTER;
    i2c_cfg.sda_io_num = CONFIG_SZPI_I2C_SDA_GPIO;
    i2c_cfg.scl_io_num = CONFIG_SZPI_I2C_SCL_GPIO;
    i2c_cfg.sda_pullup_en = GPIO_PULLUP_ENABLE;
    i2c_cfg.scl_pullup_en = GPIO_PULLUP_ENABLE;
    i2c_cfg.master.clk_speed = CONFIG_SZPI_I2C_FREQ_HZ;

    err = i2c_param_config((i2c_port_t)CONFIG_SZPI_I2C_PORT, &i2c_cfg);
    if (err != ESP_OK) {
        return err;
    }
    err = i2c_driver_install((i2c_port_t)CONFIG_SZPI_I2C_PORT, I2C_MODE_MASTER, 0, 0, 0);
    if (err != ESP_OK) {
        return err;
    }

#if CONFIG_SZPI_LCD_CS_VIA_PCA9557
    /*
     * Configure IO0 (LCD_CS), IO1 (PA_EN), IO2 (DVP_PWDN) as outputs:
     *   - Polarity inversion off (0x00)
     *   - LCD_CS = 0 (selected), PA_EN = 0 (off), DVP_PWDN = 1 (camera off)
     */
    (void)pca9557_write_reg(PCA9557_REG_POLARITY, 0x00u);
    (void)pca9557_write_reg(PCA9557_REG_OUTPUT, PCA9557_BIT_DVP_PWDN);
    err = pca9557_write_reg(PCA9557_REG_CONFIG,
                            (uint8_t)~(PCA9557_BIT_LCD_CS | PCA9557_BIT_PA_EN | PCA9557_BIT_DVP_PWDN));
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "PCA9557 init returned %s (continuing)", esp_err_to_name(err));
    }
#endif
    return ESP_OK;
}

static esp_err_t szpi_backlight_init(void) {
#if CONFIG_SZPI_LCD_BL_GPIO >= 0
    ledc_timer_config_t timer_cfg = {
        .speed_mode      = SZPI_BL_LEDC_MODE,
        .duty_resolution = SZPI_BL_LEDC_RES,
        .timer_num       = SZPI_BL_LEDC_TIMER,
        .freq_hz         = 5000,
        .clk_cfg         = LEDC_AUTO_CLK
    };
    ledc_channel_config_t ch_cfg = {
        .gpio_num   = CONFIG_SZPI_LCD_BL_GPIO,
        .speed_mode = SZPI_BL_LEDC_MODE,
        .channel    = SZPI_BL_LEDC_CHANNEL,
        .intr_type  = LEDC_INTR_DISABLE,
        .timer_sel  = SZPI_BL_LEDC_TIMER,
        .duty       = 0,
        .hpoint     = 0
    };
    esp_err_t err = ledc_timer_config(&timer_cfg);
    if (err != ESP_OK) {
        return err;
    }
    err = ledc_channel_config(&ch_cfg);
    if (err != ESP_OK) {
        return err;
    }
    return szpi_board_set_backlight((uint8_t)CONFIG_SZPI_LCD_BL_BRIGHTNESS_PCT);
#else
    return ESP_OK;
#endif
}

esp_err_t szpi_board_set_backlight(uint8_t brightness_pct) {
#if CONFIG_SZPI_LCD_BL_GPIO >= 0
    uint32_t duty;
    if (brightness_pct > 100u) {
        brightness_pct = 100u;
    }
#if CONFIG_SZPI_LCD_BL_ACTIVE_LOW
    duty = (SZPI_BL_MAX_DUTY * (100u - brightness_pct)) / 100u;
#else
    duty = (SZPI_BL_MAX_DUTY * brightness_pct) / 100u;
#endif
    esp_err_t err = ledc_set_duty(SZPI_BL_LEDC_MODE, SZPI_BL_LEDC_CHANNEL, duty);
    if (err != ESP_OK) {
        return err;
    }
    return ledc_update_duty(SZPI_BL_LEDC_MODE, SZPI_BL_LEDC_CHANNEL);
#else
    (void)brightness_pct;
    return ESP_OK;
#endif
}

static bool on_lcd_color_trans_done(esp_lcd_panel_io_handle_t panel_io,
                                    esp_lcd_panel_io_event_data_t *edata,
                                    void *user_ctx) {
    lv_disp_drv_t *disp_drv = (lv_disp_drv_t *)user_ctx;
    (void)panel_io;
    (void)edata;
    lv_disp_flush_ready(disp_drv);
    return false;
}

static void lvgl_flush_cb(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *color_map) {
    esp_lcd_panel_handle_t panel = (esp_lcd_panel_handle_t)drv->user_data;
    esp_lcd_panel_draw_bitmap(panel,
                              area->x1,
                              area->y1,
                              area->x2 + 1,
                              area->y2 + 1,
                              color_map);
}

bool szpi_board_touch_read(uint16_t *out_x, uint16_t *out_y) {
    uint8_t reg = FT6336_REG_TD_STATUS;
    uint8_t raw[5] = {0};
    uint8_t points;
    uint16_t x;
    uint16_t y;
    esp_err_t err;

    err = i2c_master_write_read_device((i2c_port_t)CONFIG_SZPI_I2C_PORT,
                                       (uint8_t)CONFIG_SZPI_FT6336_I2C_ADDR,
                                       &reg,
                                       1u,
                                       raw,
                                       sizeof(raw),
                                       pdMS_TO_TICKS(15));
    if (err != ESP_OK) {
        return false;
    }

    points = raw[0] & 0x0Fu;
    if (points == 0u || points > 2u) {
        return false;
    }

    x = (uint16_t)(((uint16_t)(raw[1] & 0x0Fu) << 8) | raw[2]);
    y = (uint16_t)(((uint16_t)(raw[3] & 0x0Fu) << 8) | raw[4]);

    if (x >= SZPI_LCD_H_RES) {
        x = SZPI_LCD_H_RES - 1u;
    }
    if (y >= SZPI_LCD_V_RES) {
        y = SZPI_LCD_V_RES - 1u;
    }

    if (out_x != NULL) {
        *out_x = x;
    }
    if (out_y != NULL) {
        *out_y = y;
    }
    return true;
}

static void lvgl_touch_read_cb(lv_indev_drv_t *drv, lv_indev_data_t *data) {
    static uint16_t last_x = 0u;
    static uint16_t last_y = 0u;
    uint16_t x = 0u;
    uint16_t y = 0u;
    (void)drv;

    if (szpi_board_touch_read(&x, &y)) {
        last_x = x;
        last_y = y;
        data->state = LV_INDEV_STATE_PR;
    } else {
        data->state = LV_INDEV_STATE_REL;
    }
    data->point.x = (lv_coord_t)last_x;
    data->point.y = (lv_coord_t)last_y;
}

static void lvgl_tick_timer_cb(void *arg) {
    (void)arg;
    lv_tick_inc(SZPI_LVGL_TICK_MS);
}

static esp_err_t szpi_lcd_and_lvgl_init(void) {
    const size_t draw_buf_pixels = (size_t)SZPI_LCD_H_RES * (size_t)CONFIG_SZPI_LCD_DRAW_BUF_LINES;
    const size_t draw_buf_bytes = draw_buf_pixels * sizeof(lv_color_t);
    spi_bus_config_t bus_cfg;
    esp_lcd_panel_io_handle_t io_handle = NULL;
    esp_lcd_panel_io_spi_config_t io_cfg;
    esp_lcd_panel_dev_config_t panel_cfg;
    lv_color_t *draw_buf_1 = NULL;
    lv_color_t *draw_buf_2 = NULL;
    esp_timer_create_args_t tick_args;
    esp_err_t err;

    /* 1. SPI2 bus with DMA sized to our partial draw buffer (e.g. 9.6 KB at 20 lines) */
    memset(&bus_cfg, 0, sizeof(bus_cfg));
    bus_cfg.sclk_io_num = CONFIG_SZPI_LCD_SPI_SCLK_GPIO;
    bus_cfg.mosi_io_num = CONFIG_SZPI_LCD_SPI_MOSI_GPIO;
    bus_cfg.miso_io_num = -1;
    bus_cfg.quadwp_io_num = -1;
    bus_cfg.quadhd_io_num = -1;
    bus_cfg.max_transfer_sz = (int)draw_buf_bytes + 8;

    err = spi_bus_initialize(SPI2_HOST, &bus_cfg, SPI_DMA_CH_AUTO);
    if (err != ESP_OK) {
        return err;
    }

    /* 2. ST7789 SPI panel IO */
    memset(&io_cfg, 0, sizeof(io_cfg));
    io_cfg.dc_gpio_num = CONFIG_SZPI_LCD_DC_GPIO;
#ifdef CONFIG_SZPI_LCD_CS_VIA_PCA9557
    io_cfg.cs_gpio_num = -1;
#else
    io_cfg.cs_gpio_num = CONFIG_SZPI_LCD_CS_GPIO;
#endif
    io_cfg.pclk_hz = (unsigned int)CONFIG_SZPI_LCD_SPI_CLOCK_MHZ * 1000u * 1000u;
    io_cfg.lcd_cmd_bits = 8;
    io_cfg.lcd_param_bits = 8;
    io_cfg.spi_mode = 0;
    io_cfg.trans_queue_depth = 10;
    io_cfg.on_color_trans_done = on_lcd_color_trans_done;
    io_cfg.user_ctx = &s_lvgl_disp_drv;

    err = esp_lcd_new_panel_io_spi((esp_lcd_spi_bus_handle_t)SPI2_HOST, &io_cfg, &io_handle);
    if (err != ESP_OK) {
        return err;
    }

    /* 3. ST7789 panel driver */
    memset(&panel_cfg, 0, sizeof(panel_cfg));
    panel_cfg.reset_gpio_num = CONFIG_SZPI_LCD_RST_GPIO;
    panel_cfg.rgb_ele_order = LCD_RGB_ELEMENT_ORDER_RGB;
    panel_cfg.bits_per_pixel = 16;

    err = esp_lcd_new_panel_st7789(io_handle, &panel_cfg, &s_panel_handle);
    if (err != ESP_OK) {
        return err;
    }

    ESP_ERROR_CHECK(esp_lcd_panel_reset(s_panel_handle));
    ESP_ERROR_CHECK(esp_lcd_panel_init(s_panel_handle));
    ESP_ERROR_CHECK(esp_lcd_panel_invert_color(s_panel_handle, true));
    ESP_ERROR_CHECK(esp_lcd_panel_disp_on_off(s_panel_handle, true));

    /* 4. LVGL init with double DMA partial draw buffers (parallel CPU render + SPI DMA flush) */
    lv_init();
    draw_buf_1 = (lv_color_t *)heap_caps_malloc(draw_buf_bytes, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    if (draw_buf_1 == NULL) {
        ESP_LOGE(TAG, "Failed to allocate LVGL draw buffer 1 (%u bytes)", (unsigned int)draw_buf_bytes);
        return ESP_ERR_NO_MEM;
    }
#if CONFIG_SZPI_LCD_DOUBLE_BUFFER
    draw_buf_2 = (lv_color_t *)heap_caps_malloc(draw_buf_bytes, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    if (draw_buf_2 == NULL) {
        ESP_LOGW(TAG, "Failed to allocate LVGL draw buffer 2 (%u bytes); falling back to single buffer",
                 (unsigned int)draw_buf_bytes);
    }
#endif
    ESP_LOGI(TAG, "LVGL %s partial draw buffer: %u lines (%u px, %u bytes each), SPI=%u MHz",
             (draw_buf_2 != NULL) ? "double" : "single",
             (unsigned int)CONFIG_SZPI_LCD_DRAW_BUF_LINES,
             (unsigned int)draw_buf_pixels,
             (unsigned int)draw_buf_bytes,
             (unsigned int)CONFIG_SZPI_LCD_SPI_CLOCK_MHZ);

    lv_disp_draw_buf_init(&s_lvgl_draw_buf, draw_buf_1, draw_buf_2, (uint32_t)draw_buf_pixels);

    lv_disp_drv_init(&s_lvgl_disp_drv);
    s_lvgl_disp_drv.hor_res = SZPI_LCD_H_RES;
    s_lvgl_disp_drv.ver_res = SZPI_LCD_V_RES;
    s_lvgl_disp_drv.flush_cb = lvgl_flush_cb;
    s_lvgl_disp_drv.draw_buf = &s_lvgl_draw_buf;
    s_lvgl_disp_drv.user_data = s_panel_handle;
    lv_disp_drv_register(&s_lvgl_disp_drv);

    /* 5. Capacitive touch input device */
    lv_indev_drv_init(&s_lvgl_indev_drv);
    s_lvgl_indev_drv.type = LV_INDEV_TYPE_POINTER;
    s_lvgl_indev_drv.read_cb = lvgl_touch_read_cb;
    lv_indev_drv_register(&s_lvgl_indev_drv);

    /* 6. Periodic LVGL tick timer */
    memset(&tick_args, 0, sizeof(tick_args));
    tick_args.callback = lvgl_tick_timer_cb;
    tick_args.name = "lvgl_tick";
    err = esp_timer_create(&tick_args, &s_lvgl_tick_timer);
    if (err != ESP_OK) {
        return err;
    }
    return esp_timer_start_periodic(s_lvgl_tick_timer, (uint64_t)SZPI_LVGL_TICK_MS * 1000u);
}

esp_err_t szpi_board_init(void) {
    esp_err_t err;

    err = szpi_i2c_and_pca9557_init();
    if (err != ESP_OK) {
        return err;
    }
    err = szpi_lcd_and_lvgl_init();
    if (err != ESP_OK) {
        return err;
    }
    return szpi_backlight_init();
}

#endif /* ESP_PLATFORM */
