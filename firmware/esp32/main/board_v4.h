#pragma once

#include <stdint.h>

#include "esp_err.h"
#include "lvgl.h"

#define RLB_DISPLAY_WIDTH 480
#define RLB_DISPLAY_HEIGHT 480
#define RLB_BOARD_REVISION "4.0"

typedef struct {
    const char *revision;
    const char *lcd_controller;
    const char *touch_controller;
    const char *io_expander;
    int width;
    int height;
    int i2c_sda;
    int i2c_scl;
} rlb_board_descriptor_t;

extern const rlb_board_descriptor_t RLB_BOARD_V4;

esp_err_t rlb_board_start(lv_disp_t **display);
bool rlb_board_setup_requested(void);
void rlb_board_display_metrics(
    uint64_t *refreshes, uint64_t *render_ms, uint64_t *pixels);
