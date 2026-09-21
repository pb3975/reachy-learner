#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

#define RLB_CA_PEM_BYTES 2048

typedef enum {
    RLB_MODE_TOUCH = 0,
    RLB_MODE_DISPLAY_ONLY = 1,
} rlb_device_mode_t;

typedef struct {
    char wifi_ssid[33];
    char wifi_password[64];
    char gateway_host[16];
    uint16_t gateway_port;
    char client_id[65];
    char device_token[257];
    char ca_pem[RLB_CA_PEM_BYTES + 1];
    rlb_device_mode_t mode;
    uint64_t action_counter;
} rlb_device_config_t;

esp_err_t rlb_config_load(rlb_device_config_t *config);
esp_err_t rlb_config_store(const rlb_device_config_t *config);
esp_err_t rlb_config_reset(void);
esp_err_t rlb_config_next_action(rlb_device_config_t *config, char *output, size_t size);
bool rlb_config_valid(const rlb_device_config_t *config);
void rlb_config_clear(rlb_device_config_t *config);
