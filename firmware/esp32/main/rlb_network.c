#include "rlb_network.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_websocket_client.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

#include "rlb_protocol.h"
#include "rlb_ui.h"

#define WIFI_CONNECTED_BIT BIT0
#define RECONNECT_MIN_MS 250
#define RECONNECT_MAX_MS 4000

static const char *TAG = "rlb_net";

typedef struct {
    rlb_device_config_t *config;
    EventGroupHandle_t wifi_events;
    SemaphoreHandle_t socket_lock;
    TaskHandle_t task;
    esp_websocket_client_handle_t client;
    char uri[64];
    char headers[288];
    char inbound[RLB_MAX_MESSAGE_BYTES + 1];
    size_t inbound_expected;
    size_t inbound_received;
    int32_t displayed_revision;
    bool awaiting_full_state;
    bool websocket_connected;
    int64_t boot_us;
    int64_t first_connect_us;
    uint32_t frame_count;
    unsigned render_timeouts;
    uint32_t wifi_disconnect_count;
    uint32_t websocket_connect_count;
    bool fatal_identity_error;
} network_state_t;

static network_state_t state;

static bool send_text(const char *message, int length)
{
    if (length <= 0 || length > RLB_MAX_MESSAGE_BYTES ||
        xSemaphoreTake(state.socket_lock, pdMS_TO_TICKS(250)) != pdTRUE) {
        return false;
    }
    const bool ready = state.websocket_connected && state.client != NULL;
    const int sent = ready
        ? esp_websocket_client_send_text(state.client, message, length, pdMS_TO_TICKS(1000))
        : -1;
    xSemaphoreGive(state.socket_lock);
    return sent == length;
}

static void send_hello(void)
{
    char message[256];
    const char *mode = state.config->mode == RLB_MODE_TOUCH
        ? "touch" : "display_only";
    const int length = rlb_protocol_build_hello(
        message, sizeof(message), state.config->client_id, mode);
    if (!send_text(message, length)) {
        rlb_ui_overlay(RLB_UI_OVERLAY_RECONNECTING, "N04");
    }
}

static void acknowledge_frame(int32_t revision)
{
    char message[96];
    const int length = rlb_protocol_build_frame_ack(
        message, sizeof(message), revision);
    (void)send_text(message, length);
}

static void handle_payload(const char *payload, size_t length)
{
    rlb_server_result_t result;
    if (!rlb_protocol_parse_server_result(payload, length, &result)) {
        ESP_LOGW(TAG, "server message rejected length=%u", (unsigned int)length);
        rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "P01");
        return;
    }
    if (result.type == RLB_SERVER_FRAME) {
        rlb_frame_t *frame = calloc(1, sizeof(*frame));
        char diagnostic[64];
        if (frame == NULL) {
            rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "D03");
            return;
        }
        const int64_t start = esp_timer_get_time();
        if (!rlb_protocol_parse_frame(payload, length, frame, diagnostic, sizeof(diagnostic))) {
            ESP_LOGW(TAG, "frame rejected: %s", diagnostic);
            rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "P06");
            free(frame);
            return;
        }
        if (!rlb_frame_revision_acceptable(
                state.displayed_revision, frame->revision,
                state.awaiting_full_state)) {
            ESP_LOGW(TAG, "stale frame ignored displayed=%ld incoming=%ld",
                (long)state.displayed_revision, (long)frame->revision);
            rlb_ui_status("Screen updated");
            free(frame);
            return;
        }
        const esp_err_t render_error = rlb_ui_render(frame);
        if (render_error != ESP_OK) {
            ESP_LOGW(TAG, "frame render failed error=%s", esp_err_to_name(render_error));
            rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "D02");
            free(frame);
            /* A display lock that times out on three consecutive frames means
             * the LVGL task is wedged (seen once: one refresh, then every frame
             * timed out while heartbeats kept flowing). Nothing on the board
             * needs saving, so a restart is the bounded recovery. */
            if (render_error == ESP_ERR_TIMEOUT && ++state.render_timeouts >= 3) {
                ESP_LOGE(TAG, "display lock stuck for %u frames; restarting", (unsigned)state.render_timeouts);
                esp_restart();
            }
            return;
        }
        state.render_timeouts = 0;
        state.displayed_revision = frame->revision;
        state.awaiting_full_state = false;
        free(frame);
        ++state.frame_count;
        acknowledge_frame(state.displayed_revision);
        const int64_t latency_us = esp_timer_get_time() - start;
        ESP_LOGI(TAG, "frame applied revision=%ld latency_ms=%lld",
            (long)state.displayed_revision, (long long)(latency_us / 1000));
        return;
    }
    if (result.type == RLB_SERVER_HEARTBEAT) {
        char response[96];
        const int length_out = rlb_protocol_build_heartbeat(
            response, sizeof(response), state.displayed_revision < 0 ? 0 : state.displayed_revision);
        (void)send_text(response, length_out);
    } else if (result.type == RLB_SERVER_ACTION_RESULT) {
        rlb_ui_action_result(
            result.accepted, result.duplicate, result.stale, result.detail);
    } else if (result.type == RLB_SERVER_ERROR) {
        rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "A01");
    }
}

static void websocket_event(
    void *argument, esp_event_base_t base, int32_t event_id, void *event_data)
{
    (void)argument;
    (void)base;
    esp_websocket_event_data_t *data = event_data;
    if (event_id == WEBSOCKET_EVENT_CONNECTED) {
        state.websocket_connected = true;
        state.displayed_revision = -1;
        state.awaiting_full_state = true;
        ++state.websocket_connect_count;
        state.fatal_identity_error = false;
        if (state.first_connect_us == 0) {
            state.first_connect_us = esp_timer_get_time();
            ESP_LOGI(TAG, "first secure connection latency_ms=%lld",
                (long long)((state.first_connect_us - state.boot_us) / 1000));
        }
        rlb_ui_status("Connected");
        send_hello();
    } else if (event_id == WEBSOCKET_EVENT_DATA) {
        if (data->op_code == 0x8 || data->op_code == 0x9 ||
            data->op_code == 0xA) {
            return;
        }
        if (data->op_code != 0x1) {
            state.inbound_expected = state.inbound_received = 0;
            rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "P05");
            return;
        }
        if (data->payload_len <= 0 || data->payload_len > RLB_MAX_MESSAGE_BYTES ||
            data->payload_offset < 0 || data->data_len < 0 ||
            data->payload_offset + data->data_len > data->payload_len) {
            state.inbound_expected = state.inbound_received = 0;
            rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "P03");
            return;
        }
        if (data->payload_offset == 0) {
            state.inbound_expected = (size_t)data->payload_len;
            state.inbound_received = 0;
        }
        if (state.inbound_expected != (size_t)data->payload_len ||
            state.inbound_received != (size_t)data->payload_offset) {
            state.inbound_expected = state.inbound_received = 0;
            rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "P04");
            return;
        }
        memcpy(state.inbound + state.inbound_received, data->data_ptr, data->data_len);
        state.inbound_received += (size_t)data->data_len;
        if (state.inbound_received == state.inbound_expected) {
            state.inbound[state.inbound_received] = '\0';
            handle_payload(state.inbound, state.inbound_received);
            explicit_bzero(state.inbound, state.inbound_received);
            state.inbound_expected = state.inbound_received = 0;
        }
    } else if (event_id == WEBSOCKET_EVENT_ERROR) {
        state.websocket_connected = false;
        if (data != NULL && data->error_handle.esp_tls_cert_verify_flags != 0) {
            state.fatal_identity_error = true;
            rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "C01");
        } else if (data != NULL &&
                   (data->error_handle.esp_ws_handshake_status_code == 401 ||
                    data->error_handle.esp_ws_handshake_status_code == 403)) {
            state.fatal_identity_error = true;
            rlb_ui_overlay(RLB_UI_OVERLAY_NEEDS_ATTENTION, "A01");
        } else {
            rlb_ui_overlay(RLB_UI_OVERLAY_RECONNECTING, "N01");
        }
        if (state.task != NULL) {
            xTaskNotifyGive(state.task);
        }
    } else if (event_id == WEBSOCKET_EVENT_DISCONNECTED ||
               event_id == WEBSOCKET_EVENT_CLOSED) {
        state.websocket_connected = false;
        if (!state.fatal_identity_error) {
            rlb_ui_overlay(RLB_UI_OVERLAY_RECONNECTING, "N01");
        }
        if (state.task != NULL) {
            xTaskNotifyGive(state.task);
        }
    }
}

static void wifi_event(
    void *argument, esp_event_base_t base, int32_t event_id, void *event_data)
{
    (void)argument;
    if (base == IP_EVENT && event_id == IP_EVENT_STA_GOT_IP) {
        ESP_LOGI(TAG, "wifi associated; starting secure gateway connection");
        xEventGroupSetBits(state.wifi_events, WIFI_CONNECTED_BIT);
    } else if (base == WIFI_EVENT && event_id == WIFI_EVENT_STA_DISCONNECTED) {
        const wifi_event_sta_disconnected_t *disconnected = event_data;
        ++state.wifi_disconnect_count;
        if (state.wifi_disconnect_count <= 3 ||
            state.wifi_disconnect_count % 10 == 0) {
            ESP_LOGW(TAG, "wifi disconnected reason=%u attempt=%lu",
                disconnected == NULL ? 0U : disconnected->reason,
                (unsigned long)state.wifi_disconnect_count);
        }
        xEventGroupClearBits(state.wifi_events, WIFI_CONNECTED_BIT);
        state.websocket_connected = false;
        if (state.task != NULL) {
            xTaskNotifyGive(state.task);
        }
    }
}

static esp_err_t start_wifi(void)
{
    esp_log_level_set("wifi", ESP_LOG_WARN);
    esp_log_level_set("esp_websocket_client", ESP_LOG_WARN);
    esp_log_level_set("transport_ws", ESP_LOG_WARN);
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t initial = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&initial));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL));
    wifi_config_t wifi = {0};
    memcpy(wifi.sta.ssid, state.config->wifi_ssid, strlen(state.config->wifi_ssid));
    memcpy(wifi.sta.password, state.config->wifi_password, strlen(state.config->wifi_password));
    wifi.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    wifi.sta.pmf_cfg.capable = true;
    wifi.sta.pmf_cfg.required = false;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi));
    explicit_bzero(&wifi, sizeof(wifi));
    return esp_wifi_start();
}

static void network_task(void *argument)
{
    (void)argument;
    state.task = xTaskGetCurrentTaskHandle();
    uint32_t reconnect_ms = RECONNECT_MIN_MS;
    for (;;) {
        rlb_ui_overlay(RLB_UI_OVERLAY_CONNECTING, NULL);
        EventBits_t bits = xEventGroupGetBits(state.wifi_events);
        if ((bits & WIFI_CONNECTED_BIT) == 0) {
            esp_wifi_connect();
            bits = xEventGroupWaitBits(
                state.wifi_events, WIFI_CONNECTED_BIT, pdFALSE, pdTRUE,
                pdMS_TO_TICKS(15000));
        }
        if ((bits & WIFI_CONNECTED_BIT) == 0) {
            rlb_ui_overlay(RLB_UI_OVERLAY_OFFLINE, "W01");
            vTaskDelay(pdMS_TO_TICKS(reconnect_ms));
            reconnect_ms = rlb_reconnect_next_ms(reconnect_ms);
            continue;
        }
        esp_websocket_client_config_t config = {
            .uri = state.uri,
            .cert_pem = state.config->ca_pem,
            .headers = state.headers,
            .buffer_size = RLB_MAX_MESSAGE_BYTES,
            .network_timeout_ms = 5000,
            .disable_auto_reconnect = true,
            .task_stack = 16384,
        };
        const uint32_t connect_count_before = state.websocket_connect_count;
        state.client = esp_websocket_client_init(&config);
        if (state.client == NULL) {
            rlb_ui_overlay(RLB_UI_OVERLAY_OFFLINE, "N02");
        } else {
            esp_websocket_register_events(
                state.client, WEBSOCKET_EVENT_ANY, websocket_event, NULL);
            (void)ulTaskNotifyTake(pdTRUE, 0);
            if (esp_websocket_client_start(state.client) == ESP_OK) {
                ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
            }
            xSemaphoreTake(state.socket_lock, portMAX_DELAY);
            state.websocket_connected = false;
            xSemaphoreGive(state.socket_lock);
            esp_websocket_client_stop(state.client);
            esp_websocket_client_destroy(state.client);
            state.client = NULL;
            (void)ulTaskNotifyTake(pdTRUE, 0);
        }
        const bool reached_gateway =
            state.websocket_connect_count != connect_count_before;
        const uint32_t delay_ms = reached_gateway
            ? RECONNECT_MIN_MS : reconnect_ms;
        if (reached_gateway) {
            reconnect_ms = RECONNECT_MIN_MS;
        } else {
            reconnect_ms = rlb_reconnect_next_ms(reconnect_ms);
        }
        vTaskDelay(pdMS_TO_TICKS(delay_ms));
    }
}

void rlb_network_action(rlb_action_t action, const char *lesson_type)
{
    if (state.config->mode != RLB_MODE_TOUCH || !state.websocket_connected ||
        state.displayed_revision < 0) {
        rlb_ui_action_result(false, false, false, "Offline");
        return;
    }
    char action_id[32];
    if (rlb_config_next_action(state.config, action_id, sizeof(action_id)) != ESP_OK) {
        rlb_ui_action_result(false, false, false, "Action storage unavailable");
        return;
    }
    char message[320];
    const int length = rlb_protocol_build_action(
        message, sizeof(message), action_id, state.displayed_revision, action, lesson_type);
    if (!send_text(message, length)) {
        rlb_ui_action_result(false, false, false, "Secure link unavailable");
    }
    explicit_bzero(message, sizeof(message));
}

esp_err_t rlb_network_start(rlb_device_config_t *config)
{
    if (!rlb_config_valid(config)) {
        return ESP_ERR_INVALID_ARG;
    }
    memset(&state, 0, sizeof(state));
    state.config = config;
    state.displayed_revision = -1;
    state.boot_us = esp_timer_get_time();
    state.wifi_events = xEventGroupCreate();
    state.socket_lock = xSemaphoreCreateMutex();
    if (state.wifi_events == NULL || state.socket_lock == NULL) {
        return ESP_ERR_NO_MEM;
    }
    snprintf(state.uri, sizeof(state.uri), "wss://%s:%u/ws/device",
        config->gateway_host, config->gateway_port);
    snprintf(state.headers, sizeof(state.headers), "Authorization: Bearer %s\r\n",
        config->device_token);
    rlb_ui_set_touch_enabled(config->mode == RLB_MODE_TOUCH);
    esp_err_t error = start_wifi();
    if (error != ESP_OK) {
        return error;
    }
    if (xTaskCreate(network_task, "rlb_network", 12288, NULL, 5, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}
