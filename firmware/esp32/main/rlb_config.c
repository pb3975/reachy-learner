#include "rlb_config.h"

#include <ctype.h>
#include <stdio.h>
#include <string.h>

#include "nvs.h"
#include "rlb_protocol.h"

#define RLB_NVS_NAMESPACE "reachy"

static bool token_string(const char *value, size_t minimum, size_t maximum)
{
    const size_t length = strnlen(value, maximum + 1);
    if (length < minimum || length > maximum) {
        return false;
    }
    for (size_t index = 0; index < length; ++index) {
        const unsigned char character = (unsigned char)value[index];
        if (!(isalnum(character) || strchr("_.:-_~", character) != NULL)) {
            return false;
        }
    }
    return true;
}

static bool local_ipv4(const char *value)
{
    unsigned int a = 0, b = 0, c = 0, d = 0;
    char trailing = '\0';
    if (sscanf(value, "%u.%u.%u.%u%c", &a, &b, &c, &d, &trailing) != 4 ||
        a > 255 || b > 255 || c > 255 || d > 255) {
        return false;
    }
    return a == 10 || (a == 172 && b >= 16 && b <= 31) ||
           (a == 192 && b == 168) || (a == 100 && b >= 64 && b <= 127);
}

bool rlb_config_valid(const rlb_device_config_t *config)
{
    if (config == NULL) {
        return false;
    }
    const size_t ssid_bytes = strnlen(config->wifi_ssid, sizeof(config->wifi_ssid));
    const size_t password_length = strnlen(
        config->wifi_password, sizeof(config->wifi_password));
    const size_t ca_length = strnlen(config->ca_pem, sizeof(config->ca_pem));
    return ssid_bytes >= 1 && ssid_bytes <= 32 &&
           password_length >= 8 && password_length <= 63 &&
           local_ipv4(config->gateway_host) && config->gateway_port != 0 &&
           token_string(config->client_id, 1, 64) &&
           token_string(config->device_token, 32, 256) &&
           ca_length >= 64 && ca_length <= RLB_CA_PEM_BYTES &&
           strncmp(config->ca_pem, "-----BEGIN CERTIFICATE-----", 27) == 0 &&
           strstr(config->ca_pem, "-----END CERTIFICATE-----") != NULL &&
           (config->mode == RLB_MODE_TOUCH ||
            config->mode == RLB_MODE_DISPLAY_ONLY);
}

void rlb_config_clear(rlb_device_config_t *config)
{
    if (config != NULL) {
        explicit_bzero(config, sizeof(*config));
    }
}

esp_err_t rlb_config_load(rlb_device_config_t *config)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    rlb_config_clear(config);
    nvs_handle_t handle = 0;
    esp_err_t error = nvs_open(RLB_NVS_NAMESPACE, NVS_READONLY, &handle);
    if (error != ESP_OK) {
        return error;
    }
    size_t size = sizeof(*config);
    error = nvs_get_blob(handle, "device", config, &size);
    nvs_close(handle);
    if (error != ESP_OK || size != sizeof(*config) || !rlb_config_valid(config)) {
        rlb_config_clear(config);
        return error == ESP_OK ? ESP_ERR_INVALID_STATE : error;
    }
    return ESP_OK;
}

esp_err_t rlb_config_store(const rlb_device_config_t *config)
{
    if (!rlb_config_valid(config)) {
        return ESP_ERR_INVALID_ARG;
    }
    nvs_handle_t handle = 0;
    esp_err_t error = nvs_open(RLB_NVS_NAMESPACE, NVS_READWRITE, &handle);
    if (error == ESP_OK) {
        error = nvs_set_blob(handle, "device", config, sizeof(*config));
    }
    if (error == ESP_OK) {
        error = nvs_commit(handle);
    }
    if (handle != 0) {
        nvs_close(handle);
    }
    return error;
}

esp_err_t rlb_config_reset(void)
{
    nvs_handle_t handle = 0;
    esp_err_t error = nvs_open(RLB_NVS_NAMESPACE, NVS_READWRITE, &handle);
    if (error == ESP_OK) {
        error = nvs_erase_all(handle);
    }
    if (error == ESP_OK) {
        error = nvs_commit(handle);
    }
    if (handle != 0) {
        nvs_close(handle);
    }
    return error;
}

esp_err_t rlb_config_next_action(
    rlb_device_config_t *config, char *output, size_t size)
{
    if (!rlb_config_valid(config) || output == NULL || size < 24) {
        return ESP_ERR_INVALID_ARG;
    }
    if (config->action_counter == UINT64_MAX) {
        return ESP_ERR_INVALID_STATE;
    }
    ++config->action_counter;
    esp_err_t error = rlb_config_store(config);
    if (error != ESP_OK) {
        --config->action_counter;
        return error;
    }
    const int written = rlb_action_id_from_counter(
        output, size, config->action_counter);
    return written > 0 && (size_t)written < size ? ESP_OK : ESP_ERR_INVALID_SIZE;
}
