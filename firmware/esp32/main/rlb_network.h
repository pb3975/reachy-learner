#pragma once

#include "esp_err.h"

#include "rlb_config.h"
#include "rlb_protocol.h"

esp_err_t rlb_network_start(rlb_device_config_t *config);
void rlb_network_action(rlb_action_t action, const char *lesson_type);
