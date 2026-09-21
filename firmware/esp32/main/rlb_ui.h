#pragma once

#include <stdbool.h>

#include "esp_err.h"

#include "rlb_protocol.h"

typedef void (*rlb_ui_action_handler_t)(rlb_action_t action, const char *lesson_type);

/* Full-screen overlay wording shared with the laptop emulator. The order
 * matches OVERLAY_MESSAGES in reachy_learning/display/labels.py. */
typedef enum {
    RLB_UI_OVERLAY_CONNECTING,
    RLB_UI_OVERLAY_RECONNECTING,
    RLB_UI_OVERLAY_OFFLINE,
    RLB_UI_OVERLAY_TIMED_OUT,
    RLB_UI_OVERLAY_SETUP,
    RLB_UI_OVERLAY_NEEDS_ATTENTION,
    RLB_UI_OVERLAY_PAUSED,
    RLB_UI_OVERLAY_STOPPED,
} rlb_ui_overlay_t;

esp_err_t rlb_ui_init(rlb_ui_action_handler_t action_handler);
void rlb_ui_set_touch_enabled(bool enabled);
esp_err_t rlb_ui_render(const rlb_frame_t *frame);
/* Show a canonical blocking overlay; `code` is an optional short diagnostic
 * code appended to the child-safe detail (never a payload or identifier). */
void rlb_ui_overlay(rlb_ui_overlay_t kind, const char *code);
/* Update only the one-line status; hides any connection overlay. */
void rlb_ui_status(const char *status);
void rlb_ui_setup_message(const char *title, const char *detail);
void rlb_ui_action_result(bool accepted, bool duplicate, bool stale, const char *detail);
