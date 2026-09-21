#pragma once

#include "esp_err.h"

#include "rlb_config.h"

typedef void (*rlb_provision_status_fn)(const char *title, const char *detail);

esp_err_t rlb_provision_parse(
    const char *payload, size_t length, rlb_device_config_t *config);
esp_err_t rlb_provision_wait(
    rlb_device_config_t *config, bool allow_reset,
    rlb_provision_status_fn status_callback);
