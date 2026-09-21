#include <inttypes.h>
#include <stdlib.h>

#include "esp_check.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs_flash.h"
#include "sdkconfig.h"

#include "board_v4.h"
#include "rlb_config.h"
#include "rlb_network.h"
#include "rlb_provisioning.h"
#include "rlb_ui.h"

static const char *TAG = "reachy_display";

static void health_task(void *argument)
{
    (void)argument;
    uint64_t previous_refreshes = 0;
    int64_t previous_sample_us = esp_timer_get_time();
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(30000));
        uint64_t refreshes = 0;
        uint64_t render_ms = 0;
        uint64_t pixels = 0;
        rlb_board_display_metrics(&refreshes, &render_ms, &pixels);
        const int64_t sample_us = esp_timer_get_time();
        const uint64_t interval_ms =
            (uint64_t)((sample_us - previous_sample_us) / 1000);
        const uint64_t interval_refreshes = refreshes - previous_refreshes;
        const uint64_t refresh_hz_x100 = interval_ms == 0 ? 0 :
            (interval_refreshes * 100000) / interval_ms;
        ESP_LOGI(TAG,
            "health uptime_s=%" PRId64 " min_internal_heap=%u free_psram=%u "
            "display_refreshes=%" PRIu64 " render_ms=%" PRIu64 " "
            "refresh_hz_x100=%" PRIu64 " interval_ms=%" PRIu64 " pixels=%" PRIu64,
            esp_timer_get_time() / 1000000,
            heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
            heap_caps_get_free_size(MALLOC_CAP_SPIRAM), refreshes,
            render_ms, refresh_hz_x100, interval_ms, pixels);
        previous_refreshes = refreshes;
        previous_sample_us = sample_us;
    }
}

void app_main(void)
{
    const int64_t boot_started_us = esp_timer_get_time();
    esp_err_t error = nvs_flash_init();
    if (error == ESP_ERR_NVS_NO_FREE_PAGES || error == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        error = nvs_flash_init();
    }
    ESP_ERROR_CHECK(error);

    lv_disp_t *display = NULL;
    ESP_ERROR_CHECK(rlb_board_start(&display));
    ESP_ERROR_CHECK(rlb_ui_init(rlb_network_action));
    ESP_LOGI(TAG,
        "board ready pcb_rev=%s lcd=%s touch=%s expander=%s flash_mb=16 psram_mb=8",
        RLB_BOARD_V4.revision, RLB_BOARD_V4.lcd_controller,
        RLB_BOARD_V4.touch_controller, RLB_BOARD_V4.io_expander);

    rlb_device_config_t *config = calloc(1, sizeof(*config));
    if (config == NULL) {
        rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "D01");
        return;
    }
    const bool setup_requested = rlb_board_setup_requested();
    const bool configured = rlb_config_load(config) == ESP_OK;
    if (!configured || setup_requested) {
        ESP_LOGI(TAG, "local USB provisioning mode");
        ESP_ERROR_CHECK(rlb_provision_wait(config, setup_requested, rlb_ui_setup_message));
    }
#if CONFIG_RLB_FORCE_DISPLAY_ONLY
    config->mode = RLB_MODE_DISPLAY_ONLY;
#endif
    /* The previous reset's cause (an esp_reset_reason_t number: 1 power-on,
     * 3 software, 7/8 watchdog, 9 brownout, 4 panic) is the one board fact that
     * tells a boot loop's power fault from a firmware fault; it is logged before
     * the radio starts so it survives an early reset. */
    ESP_LOGI(TAG, "previous reset reason=%d", (int)esp_reset_reason());
    ESP_ERROR_CHECK(rlb_network_start(config));
    ESP_LOGI(TAG, "application ready boot_ms=%" PRId64,
        (esp_timer_get_time() - boot_started_us) / 1000);
    xTaskCreate(health_task, "rlb_health", 3072, NULL, 1, NULL);
}
