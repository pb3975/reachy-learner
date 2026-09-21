#include "board_v4.h"

#include "bsp/esp-bsp.h"
#include "driver/gpio.h"
#include "esp_check.h"
#include "esp_rom_sys.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

const rlb_board_descriptor_t RLB_BOARD_V4 = {
    .revision = RLB_BOARD_REVISION,
    .lcd_controller = "ST7701S",
    .touch_controller = "GT911",
    .io_expander = "CH32V003@0x24",
    .width = RLB_DISPLAY_WIDTH,
    .height = RLB_DISPLAY_HEIGHT,
    .i2c_sda = 15,
    .i2c_scl = 7,
};

_Static_assert(BSP_LCD_H_RES == RLB_DISPLAY_WIDTH, "Unexpected BSP width");
_Static_assert(BSP_LCD_V_RES == RLB_DISPLAY_HEIGHT, "Unexpected BSP height");
_Static_assert(BSP_I2C_SDA == GPIO_NUM_15, "Unexpected V4 SDA pin");
_Static_assert(BSP_I2C_SCL == GPIO_NUM_7, "Unexpected V4 SCL pin");

static uint64_t display_refreshes;
static uint64_t display_render_ms;
static uint64_t display_pixels;
static void (*previous_monitor_cb)(lv_disp_drv_t *, uint32_t, uint32_t);

static void display_monitor(lv_disp_drv_t *driver, uint32_t time, uint32_t pixels)
{
    __atomic_add_fetch(&display_refreshes, 1, __ATOMIC_RELAXED);
    __atomic_add_fetch(&display_render_ms, time, __ATOMIC_RELAXED);
    __atomic_add_fetch(&display_pixels, pixels, __ATOMIC_RELAXED);
    if (previous_monitor_cb != NULL) {
        previous_monitor_cb(driver, time, pixels);
    }
}

static void recover_shared_i2c_bus(void)
{
    gpio_config_t config = {
        .pin_bit_mask = (1ULL << BSP_I2C_SDA) | (1ULL << BSP_I2C_SCL),
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&config));
    esp_rom_delay_us(20);
    ESP_ERROR_CHECK(gpio_set_direction(BSP_I2C_SCL, GPIO_MODE_OUTPUT_OD));
    ESP_ERROR_CHECK(gpio_set_pull_mode(BSP_I2C_SCL, GPIO_PULLUP_ONLY));
    ESP_ERROR_CHECK(gpio_set_level(BSP_I2C_SCL, 1));
    for (int pulse = 0; pulse < 9 && gpio_get_level(BSP_I2C_SDA) == 0; ++pulse) {
        ESP_ERROR_CHECK(gpio_set_level(BSP_I2C_SCL, 0));
        esp_rom_delay_us(10);
        ESP_ERROR_CHECK(gpio_set_level(BSP_I2C_SCL, 1));
        esp_rom_delay_us(10);
    }
    ESP_ERROR_CHECK(gpio_set_direction(BSP_I2C_SDA, GPIO_MODE_OUTPUT_OD));
    ESP_ERROR_CHECK(gpio_set_pull_mode(BSP_I2C_SDA, GPIO_PULLUP_ONLY));
    ESP_ERROR_CHECK(gpio_set_level(BSP_I2C_SDA, 0));
    esp_rom_delay_us(10);
    ESP_ERROR_CHECK(gpio_set_level(BSP_I2C_SCL, 1));
    esp_rom_delay_us(10);
    ESP_ERROR_CHECK(gpio_set_level(BSP_I2C_SDA, 1));
    ESP_ERROR_CHECK(gpio_set_direction(BSP_I2C_SDA, GPIO_MODE_INPUT));
    ESP_ERROR_CHECK(gpio_set_direction(BSP_I2C_SCL, GPIO_MODE_INPUT));
    vTaskDelay(pdMS_TO_TICKS(20));
}

esp_err_t rlb_board_start(lv_disp_t **display)
{
    if (display == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    recover_shared_i2c_bus();
    *display = bsp_display_start();
    if (*display == NULL) {
        return ESP_FAIL;
    }
    previous_monitor_cb = (*display)->driver->monitor_cb;
    (*display)->driver->monitor_cb = display_monitor;
    return bsp_display_brightness_set(82);
}

void rlb_board_display_metrics(
    uint64_t *refreshes, uint64_t *render_ms, uint64_t *pixels)
{
    if (refreshes != NULL) {
        *refreshes = __atomic_load_n(&display_refreshes, __ATOMIC_RELAXED);
    }
    if (render_ms != NULL) {
        *render_ms = __atomic_load_n(&display_render_ms, __ATOMIC_RELAXED);
    }
    if (pixels != NULL) {
        *pixels = __atomic_load_n(&display_pixels, __ATOMIC_RELAXED);
    }
}

bool rlb_board_setup_requested(void)
{
    gpio_config_t config = {
        .pin_bit_mask = 1ULL << GPIO_NUM_0,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    if (gpio_config(&config) != ESP_OK || gpio_get_level(GPIO_NUM_0) != 0) {
        return false;
    }
    for (int sample = 0; sample < 20; ++sample) {
        vTaskDelay(pdMS_TO_TICKS(100));
        if (gpio_get_level(GPIO_NUM_0) != 0) {
            return false;
        }
    }
    return true;
}
