#include "display_bridge.h"
#include "display_protocol.h"
#include "display_transport.h"
#include "display_ui.h"
#include "szpi_board.h"

#ifdef ESP_PLATFORM

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>

static const char *TAG = "app_main";

/* Strict SRAM task stack budget (spec Sec 14: UI 8 KB + Transport 4 KB + Main 4 KB) */
#define UI_TASK_STACK_BYTES         8192u
#define TRANSPORT_TASK_STACK_BYTES  4096u
#define UI_TASK_PRIORITY            4u
#define TRANSPORT_TASK_PRIORITY     5u

#define CMD_QUEUE_LENGTH            8u
#define UI_REFRESH_PERIOD_MS        10u
#define TRANSPORT_RX_WAIT_MS        20u

typedef struct {
    display_action_t action;
    display_mode_t mode;
} ui_cmd_msg_t;

static QueueHandle_t s_state_queue = NULL; /* length=1 overwrite queue (Transport -> UI) */
static QueueHandle_t s_cmd_queue = NULL;   /* length=8 fixed queue (UI -> Transport) */
static display_ui_t s_ui;

static uint64_t monotonic_ms(void) {
    return (uint64_t)(esp_timer_get_time() / 1000LL);
}

/* Non-blocking callback invoked from UI task on button tap */
static void on_ui_touch_cmd(display_action_t action, display_mode_t mode, void *user_ctx) {
    ui_cmd_msg_t msg;
    (void)user_ctx;

    msg.action = action;
    msg.mode = mode;
    if (s_cmd_queue != NULL) {
        if (xQueueSend(s_cmd_queue, &msg, 0) != pdTRUE) {
            ESP_LOGW(TAG, "Command queue full; dropping touch action=%d", (int)action);
        }
    }
}

/* Dedicated Transport & Protocol Task (4 KB stack): never blocks LVGL */
static void transport_task(void *arg) {
    static display_transport_t transport;
    static display_uart_ctx_t uart_ctx;
    static display_bridge_t bridge;
    display_uart_config_t uart_cfg;
    ui_cmd_msg_t cmd_msg;
    (void)arg;

    uart_cfg.uart_port = CONFIG_SZPI_UART_PORT;
    uart_cfg.tx_gpio = CONFIG_SZPI_UART_TX_GPIO;
    uart_cfg.rx_gpio = CONFIG_SZPI_UART_RX_GPIO;
    uart_cfg.baud_rate = CONFIG_SZPI_UART_BAUD_RATE;
    uart_cfg.rx_ring_buf_size = (size_t)CONFIG_SZPI_UART_RX_BUF_SIZE;
    uart_cfg.tx_ring_buf_size = 512u;

    display_transport_uart_init(&transport, &uart_ctx, &uart_cfg);
    display_bridge_init(&bridge, &transport, CONFIG_SZPI_FW_VERSION);

    if (display_bridge_open(&bridge) != 0) {
        ESP_LOGE(TAG, "Failed to open UART%d transport", CONFIG_SZPI_UART_PORT);
        vTaskDelete(NULL);
        return;
    }

    /* Push initial offline state snapshot */
    xQueueOverwrite(s_state_queue, display_bridge_state(&bridge));

    for (;;) {
        bool state_dirty = false;

        /* 1. Drain queued touch commands from UI task */
        while (xQueueReceive(s_cmd_queue, &cmd_msg, 0) == pdTRUE) {
            uint32_t cmd_id = 0u;
            display_bridge_result_t rc = display_bridge_send_cmd(&bridge,
                                                                 cmd_msg.action,
                                                                 cmd_msg.mode,
                                                                 &cmd_id);
            if (rc == DISPLAY_BRIDGE_OK) {
                state_dirty = true;
            } else {
                ESP_LOGW(TAG, "Send cmd failed (action=%d, rc=%d)", (int)cmd_msg.action, (int)rc);
            }
        }

        /* 2. Run 2s ping, chunked UART RX -> jsmn protocol parser, and 6s offline tick */
        if (display_bridge_step(&bridge, monotonic_ms(), TRANSPORT_RX_WAIT_MS)) {
            state_dirty = true;
        }

        /* 3. Hand off structured state snapshot to UI task without blocking */
        if (state_dirty) {
            xQueueOverwrite(s_state_queue, display_bridge_state(&bridge));
        }
    }
}

/* Dedicated LVGL UI Task (8 KB stack): smooth touch & partial-buffer refresh */
static void ui_task(void *arg) {
    display_state_t snapshot;
    (void)arg;

    ESP_ERROR_CHECK(szpi_board_init());
    display_ui_init(&s_ui, on_ui_touch_cmd, NULL);

    for (;;) {
        uint32_t next_ms;
        if (xQueueReceive(s_state_queue, &snapshot, 0) == pdTRUE) {
            display_ui_apply_state(&s_ui, &snapshot);
        }
        next_ms = lv_timer_handler();
        if (next_ms < 5u) {
            next_ms = 5u;
        } else if (next_ms > UI_REFRESH_PERIOD_MS) {
            next_ms = UI_REFRESH_PERIOD_MS;
        }
        vTaskDelay(pdMS_TO_TICKS(next_ms));
    }
}

void app_main(void) {
    ESP_LOGI(TAG, "Edge AIGC Display Terminal starting (fw=%s, UART%d=%d 8N1)",
             CONFIG_SZPI_FW_VERSION,
             CONFIG_SZPI_UART_PORT,
             CONFIG_SZPI_UART_BAUD_RATE);

    s_state_queue = xQueueCreate(1u, sizeof(display_state_t));
    s_cmd_queue = xQueueCreate(CMD_QUEUE_LENGTH, sizeof(ui_cmd_msg_t));
    if (s_state_queue == NULL || s_cmd_queue == NULL) {
        ESP_LOGE(TAG, "Failed to create inter-task FreeRTOS queues");
        return;
    }

    if (xTaskCreate(ui_task, "ui_task", UI_TASK_STACK_BYTES, NULL, UI_TASK_PRIORITY, NULL) != pdPASS) {
        ESP_LOGE(TAG, "Failed to create ui_task");
        return;
    }

    if (xTaskCreate(transport_task,
                    "transport_task",
                    TRANSPORT_TASK_STACK_BYTES,
                    NULL,
                    TRANSPORT_TASK_PRIORITY,
                    NULL) != pdPASS) {
        ESP_LOGE(TAG, "Failed to create transport_task");
        return;
    }

    /*
     * Main task (4 KB stack) doubles as periodic SRAM budget watchdog.
     * Logs go to native USB Serial/JTAG console only (UART0 stays clean).
     */
    for (;;) {
        size_t free_internal = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
        size_t min_free_internal = heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL);

        if (min_free_internal < (size_t)CONFIG_SZPI_HEAP_MIN_FREE_WARN_BYTES) {
            ESP_LOGW(TAG,
                     "SRAM LOW WATERMARK: min_free=%u B (< %u B red line), cur_free=%u B",
                     (unsigned int)min_free_internal,
                     (unsigned int)CONFIG_SZPI_HEAP_MIN_FREE_WARN_BYTES,
                     (unsigned int)free_internal);
        } else {
            ESP_LOGI(TAG,
                     "SRAM monitor: cur_free=%u B, min_free=%u B (red line >= %u B)",
                     (unsigned int)free_internal,
                     (unsigned int)min_free_internal,
                     (unsigned int)CONFIG_SZPI_HEAP_MIN_FREE_WARN_BYTES);
        }

        vTaskDelay(pdMS_TO_TICKS(CONFIG_SZPI_HEAP_MONITOR_INTERVAL_MS));
    }
}

#endif /* ESP_PLATFORM */
