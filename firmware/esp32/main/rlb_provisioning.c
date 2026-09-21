#include "rlb_provisioning.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "rlb_protocol.h"

#define RLB_PROVISION_MAX_BYTES 8192
#define RLB_PROVISION_READ_TIMEOUT_US (10LL * 1000 * 1000)

static size_t read_payload(char *payload, size_t length)
{
    size_t received = 0;
    const int64_t deadline = esp_timer_get_time() + RLB_PROVISION_READ_TIMEOUT_US;
    while (received < length && esp_timer_get_time() < deadline) {
        const size_t chunk = fread(payload + received, 1, length - received, stdin);
        received += chunk;
        if (chunk == 0) {
            clearerr(stdin);
            vTaskDelay(pdMS_TO_TICKS(2));
        }
    }
    return received;
}

static bool exact_fields(const cJSON *object, const char *const *allowed, size_t count)
{
    if (!cJSON_IsObject(object)) {
        return false;
    }
    bool present[count];
    memset(present, 0, sizeof(present));
    size_t seen = 0;
    for (const cJSON *item = object->child; item != NULL; item = item->next) {
        int found = -1;
        for (size_t index = 0; index < count; ++index) {
            if (strcmp(item->string, allowed[index]) == 0) {
                found = (int)index;
                break;
            }
        }
        if (found < 0 || present[found]) {
            return false;
        }
        present[found] = true;
        ++seen;
    }
    return seen == count;
}

static bool copy_required(
    const cJSON *root, const char *key, char *output, size_t output_size)
{
    const cJSON *value = cJSON_GetObjectItemCaseSensitive(root, key);
    if (!cJSON_IsString(value) || value->valuestring == NULL) {
        return false;
    }
    const size_t length = strlen(value->valuestring);
    if (length == 0 || length >= output_size) {
        return false;
    }
    memcpy(output, value->valuestring, length + 1);
    return true;
}

esp_err_t rlb_provision_parse(
    const char *payload, size_t length, rlb_device_config_t *config)
{
    if (payload == NULL || config == NULL || length == 0 ||
        length > RLB_PROVISION_MAX_BYTES || !rlb_valid_utf8(payload, length)) {
        return ESP_ERR_INVALID_ARG;
    }
    static const char *const fields[] = {
        "command", "wifi_ssid", "wifi_password", "gateway_host", "gateway_port",
        "client_id", "device_token", "ca_pem", "mode",
    };
    const char *end = NULL;
    cJSON *root = cJSON_ParseWithLengthOpts(payload, length, &end, false);
    if (root == NULL || end != payload + length ||
        !exact_fields(root, fields, sizeof(fields) / sizeof(fields[0]))) {
        cJSON_Delete(root);
        return ESP_ERR_INVALID_ARG;
    }
    const cJSON *command = cJSON_GetObjectItemCaseSensitive(root, "command");
    const cJSON *port = cJSON_GetObjectItemCaseSensitive(root, "gateway_port");
    const cJSON *mode = cJSON_GetObjectItemCaseSensitive(root, "mode");
    rlb_device_config_t candidate = {0};
    bool valid = cJSON_IsString(command) && strcmp(command->valuestring, "provision") == 0 &&
        cJSON_IsNumber(port) && port->valuedouble == port->valueint &&
        port->valueint >= 1 && port->valueint <= 65535 && cJSON_IsString(mode) &&
        copy_required(root, "wifi_ssid", candidate.wifi_ssid, sizeof(candidate.wifi_ssid)) &&
        copy_required(root, "wifi_password", candidate.wifi_password, sizeof(candidate.wifi_password)) &&
        copy_required(root, "gateway_host", candidate.gateway_host, sizeof(candidate.gateway_host)) &&
        copy_required(root, "client_id", candidate.client_id, sizeof(candidate.client_id)) &&
        copy_required(root, "device_token", candidate.device_token, sizeof(candidate.device_token)) &&
        copy_required(root, "ca_pem", candidate.ca_pem, sizeof(candidate.ca_pem));
    if (valid) {
        candidate.gateway_port = (uint16_t)port->valueint;
        if (strcmp(mode->valuestring, "touch") == 0) {
            candidate.mode = RLB_MODE_TOUCH;
        } else if (strcmp(mode->valuestring, "display_only") == 0) {
            candidate.mode = RLB_MODE_DISPLAY_ONLY;
        } else {
            valid = false;
        }
    }
    valid = valid && rlb_config_valid(&candidate);
    cJSON_Delete(root);
    if (!valid) {
        rlb_config_clear(&candidate);
        return ESP_ERR_INVALID_ARG;
    }
    memcpy(config, &candidate, sizeof(*config));
    rlb_config_clear(&candidate);
    return ESP_OK;
}

static bool is_reset_message(const char *payload, size_t length)
{
    static const char *const fields[] = {"command"};
    const char *end = NULL;
    cJSON *root = cJSON_ParseWithLengthOpts(payload, length, &end, false);
    const cJSON *command = root == NULL
        ? NULL : cJSON_GetObjectItemCaseSensitive(root, "command");
    const bool reset = root != NULL && end == payload + length &&
        exact_fields(root, fields, 1) && cJSON_IsString(command) &&
        strcmp(command->valuestring, "reset") == 0;
    cJSON_Delete(root);
    return reset;
}

esp_err_t rlb_provision_wait(
    rlb_device_config_t *config, bool allow_reset,
    rlb_provision_status_fn status_callback)
{
    if (config == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    setvbuf(stdin, NULL, _IONBF, 0);
    setvbuf(stdout, NULL, _IONBF, 0);
    if (status_callback != NULL) {
        status_callback("USB setup", "Ask a grown-up to finish setup.");
    }
    char header[32];
    char *payload = malloc(RLB_PROVISION_MAX_BYTES + 1);
    if (payload == NULL) {
        return ESP_ERR_NO_MEM;
    }
    for (;;) {
        if (fgets(header, sizeof(header), stdin) == NULL) {
            clearerr(stdin);
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }
        unsigned int length = 0;
        char trailing = '\0';
        if (sscanf(header, "RLBP1 %u%c", &length, &trailing) != 2 ||
            trailing != '\n' || length == 0 || length > RLB_PROVISION_MAX_BYTES) {
            puts("RLBP1 ERROR invalid_header");
            continue;
        }
        const size_t received = read_payload(payload, length);
        if (received != length) {
            explicit_bzero(payload, RLB_PROVISION_MAX_BYTES + 1);
            puts("RLBP1 ERROR incomplete_payload");
            clearerr(stdin);
            continue;
        }
        payload[length] = '\0';
        if (allow_reset && is_reset_message(payload, length)) {
            const esp_err_t error = rlb_config_reset();
            explicit_bzero(payload, RLB_PROVISION_MAX_BYTES + 1);
            if (error == ESP_OK) {
                puts("RLBP1 OK");
                free(payload);
                esp_restart();
            }
            puts("RLBP1 ERROR storage");
            continue;
        }
        esp_err_t error = rlb_provision_parse(payload, length, config);
        explicit_bzero(payload, RLB_PROVISION_MAX_BYTES + 1);
        if (error == ESP_OK) {
            error = rlb_config_store(config);
        }
        if (error == ESP_OK) {
            puts("RLBP1 OK");
            free(payload);
            return ESP_OK;
        }
        rlb_config_clear(config);
        puts("RLBP1 ERROR invalid_configuration");
    }
}
