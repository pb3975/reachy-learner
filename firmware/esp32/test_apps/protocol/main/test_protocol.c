#include <stdio.h>
#include <string.h>

#include "unity.h"

#include "rlb_config.h"
#include "rlb_protocol.h"
#include "rlb_provisioning.h"

static const char *VALID_FRAME =
    "{\"protocol_version\":1,\"type\":\"frame\",\"full_state\":true,\"frame\":{"
    "\"revision\":18,\"kind\":\"question\",\"lifecycle\":\"completed\","
    "\"spoken_text\":\"How many dots?\",\"display_text\":\"How many dots?\","
    "\"robot_behavior\":\"listen\",\"activity\":{\"domain\":\"math\","
    "\"activity_id\":\"math-1\",\"skill\":\"counting\",\"visual_kind\":\"objects\","
    "\"visual_values\":[\"star\",\"4\"],\"manual_confirmation\":false,\"simulated\":false},"
    "\"assets\":[],\"progress\":null,\"available_lessons\":[],"
    "\"actions\":[\"repeat\",\"hint\",\"skip\",\"stop\"],\"error\":null}}";

TEST_CASE("strict frame parsing accepts complete protocol v1", "[protocol]")
{
    rlb_frame_t frame;
    char diagnostic[64];
    TEST_ASSERT_TRUE(rlb_protocol_parse_frame(
        VALID_FRAME, strlen(VALID_FRAME), &frame, diagnostic, sizeof(diagnostic)));
    TEST_ASSERT_EQUAL_INT32(18, frame.revision);
    TEST_ASSERT_EQUAL(RLB_FRAME_QUESTION, frame.kind);
    TEST_ASSERT_EQUAL(RLB_LIFECYCLE_COMPLETED, frame.lifecycle);
    TEST_ASSERT_EQUAL_STRING("How many dots?", frame.display_text);
    TEST_ASSERT_EQUAL(4, frame.action_count);
}

TEST_CASE("strict frame parsing rejects unknown fields and oversized messages", "[protocol]")
{
    char changed[2048];
    snprintf(changed, sizeof(changed), "%.*s,\"unknown\":true}",
        (int)strlen(VALID_FRAME) - 1, VALID_FRAME);
    rlb_frame_t frame;
    TEST_ASSERT_FALSE(rlb_protocol_parse_frame(
        changed, strlen(changed), &frame, NULL, 0));
    char oversized[RLB_MAX_MESSAGE_BYTES + 2];
    memset(oversized, ' ', sizeof(oversized));
    TEST_ASSERT_FALSE(rlb_protocol_parse_frame(
        oversized, sizeof(oversized), &frame, NULL, 0));
    const char *duplicate =
        "{\"protocol_version\":1,\"protocol_version\":1,\"type\":\"frame\","
        "\"full_state\":true,\"frame\":{}}";
    TEST_ASSERT_FALSE(rlb_protocol_parse_frame(
        duplicate, strlen(duplicate), &frame, NULL, 0));
}

TEST_CASE("ASL frames accept up to four unique local assets", "[protocol]")
{
    const char *payload =
        "{\"protocol_version\":1,\"type\":\"frame\",\"full_state\":true,\"frame\":{"
        "\"revision\":19,\"kind\":\"asl_reference_card\",\"lifecycle\":\"completed\","
        "\"spoken_text\":null,\"display_text\":\"Sign A, then B\","
        "\"robot_behavior\":\"idle\",\"activity\":null,"
        "\"assets\":[\"asl_letter_a\",\"asl_letter_b\"],\"progress\":null,"
        "\"available_lessons\":[],\"actions\":[\"confirm_asl\",\"stop\"],"
        "\"error\":null}}";
    rlb_frame_t frame;
    TEST_ASSERT_TRUE(rlb_protocol_parse_frame(
        payload, strlen(payload), &frame, NULL, 0));
    TEST_ASSERT_EQUAL_UINT32(2, frame.asl_letter_count);
    TEST_ASSERT_EQUAL_CHAR('a', frame.asl_letters[0]);
    TEST_ASSERT_EQUAL_CHAR('b', frame.asl_letters[1]);
}

TEST_CASE("geography frames carry five lessons, the domain, and picture choices", "[protocol]")
{
    const char *payload =
        "{\"protocol_version\":1,\"type\":\"frame\",\"full_state\":true,\"frame\":{"
        "\"revision\":21,\"kind\":\"question\",\"lifecycle\":\"completed\","
        "\"spoken_text\":\"Where is this? Japan, United States, or Mexico?\","
        "\"display_text\":\"Where is this? Japan, United States, or Mexico?\","
        "\"robot_behavior\":\"listen\",\"activity\":{\"domain\":\"geography\","
        "\"activity_id\":\"geography-0001\",\"skill\":\"landmark_recognition\","
        "\"visual_kind\":\"picture_choice\","
        "\"visual_values\":[\"landmark-japan\",\"Japan\",\"United States\",\"Mexico\"],"
        "\"manual_confirmation\":false,\"simulated\":false},"
        "\"assets\":[],\"progress\":null,"
        "\"available_lessons\":[\"math\",\"phonics\",\"geography\",\"asl\",\"mixed\"],"
        "\"actions\":[\"repeat\",\"skip\",\"hint\",\"stop\"],\"error\":null}}";
    rlb_frame_t frame;
    TEST_ASSERT_TRUE(rlb_protocol_parse_frame(payload, strlen(payload), &frame, NULL, 0));
    TEST_ASSERT_EQUAL_STRING("geography", frame.activity.domain);
    TEST_ASSERT_EQUAL_STRING("picture_choice", frame.activity.visual_kind);
    TEST_ASSERT_EQUAL_UINT32(4, frame.activity.visual_value_count);
    TEST_ASSERT_EQUAL_STRING("United States", frame.activity.visual_values[2]);
    TEST_ASSERT_EQUAL_UINT32(5, frame.lesson_count);
    TEST_ASSERT_EQUAL_STRING("geography", frame.lessons[2]);

    /* A sixth lesson, an unknown lesson, and an unknown visual kind are rejected. */
    const char *six =
        "{\"protocol_version\":1,\"type\":\"frame\",\"full_state\":true,\"frame\":{"
        "\"revision\":0,\"kind\":\"lesson_choice\",\"lifecycle\":\"idle\","
        "\"spoken_text\":null,\"display_text\":\"Choose\",\"robot_behavior\":\"idle\","
        "\"activity\":null,\"assets\":[],\"progress\":null,"
        "\"available_lessons\":[\"math\",\"phonics\",\"geography\",\"asl\",\"mixed\",\"math\"],"
        "\"actions\":[\"choose_lesson\"],\"error\":null}}";
    TEST_ASSERT_FALSE(rlb_protocol_parse_frame(six, strlen(six), &frame, NULL, 0));
    const char *unknown_lesson =
        "{\"protocol_version\":1,\"type\":\"frame\",\"full_state\":true,\"frame\":{"
        "\"revision\":0,\"kind\":\"lesson_choice\",\"lifecycle\":\"idle\","
        "\"spoken_text\":null,\"display_text\":\"Choose\",\"robot_behavior\":\"idle\","
        "\"activity\":null,\"assets\":[],\"progress\":null,"
        "\"available_lessons\":[\"history\"],\"actions\":[\"choose_lesson\"],\"error\":null}}";
    TEST_ASSERT_FALSE(rlb_protocol_parse_frame(unknown_lesson, strlen(unknown_lesson), &frame, NULL, 0));
    char unknown_kind[1024];
    snprintf(unknown_kind, sizeof(unknown_kind), "%s", payload);
    char *kind = strstr(unknown_kind, "picture_choice");
    memcpy(kind, "picture_chance", 14);
    TEST_ASSERT_FALSE(rlb_protocol_parse_frame(unknown_kind, strlen(unknown_kind), &frame, NULL, 0));
}

TEST_CASE("reconnect backoff is bounded exponential", "[reconnect]")
{
    TEST_ASSERT_EQUAL_UINT32(250, rlb_reconnect_next_ms(0));
    TEST_ASSERT_EQUAL_UINT32(500, rlb_reconnect_next_ms(250));
    TEST_ASSERT_EQUAL_UINT32(1000, rlb_reconnect_next_ms(500));
    TEST_ASSERT_EQUAL_UINT32(2000, rlb_reconnect_next_ms(1000));
    TEST_ASSERT_EQUAL_UINT32(4000, rlb_reconnect_next_ms(2000));
    TEST_ASSERT_EQUAL_UINT32(4000, rlb_reconnect_next_ms(4000));
}

TEST_CASE("first full state after reconnect resets the revision epoch", "[reconnect]")
{
    TEST_ASSERT_TRUE(rlb_frame_revision_acceptable(42, 1, true));
    TEST_ASSERT_FALSE(rlb_frame_revision_acceptable(42, 1, false));
    TEST_ASSERT_TRUE(rlb_frame_revision_acceptable(42, 42, false));
    TEST_ASSERT_TRUE(rlb_frame_revision_acceptable(42, 43, false));
    TEST_ASSERT_FALSE(rlb_frame_revision_acceptable(-1, -1, true));
}

TEST_CASE("server results reject missing fields and invalid lifecycle values", "[protocol]")
{
    rlb_server_result_t result;
    const char *valid =
        "{\"protocol_version\":1,\"type\":\"heartbeat_ack\","
        "\"revision\":9,\"lifecycle\":\"connected\"}";
    TEST_ASSERT_TRUE(rlb_protocol_parse_server_result(
        valid, strlen(valid), &result));
    TEST_ASSERT_EQUAL(RLB_SERVER_HEARTBEAT_ACK, result.type);

    const char *missing =
        "{\"protocol_version\":1,\"type\":\"heartbeat_ack\",\"revision\":9}";
    TEST_ASSERT_FALSE(rlb_protocol_parse_server_result(
        missing, strlen(missing), &result));
    const char *invalid =
        "{\"protocol_version\":1,\"type\":\"heartbeat_ack\","
        "\"revision\":9,\"lifecycle\":\"mystery\"}";
    TEST_ASSERT_FALSE(rlb_protocol_parse_server_result(
        invalid, strlen(invalid), &result));
}

TEST_CASE("action ids are bounded deterministic counters", "[action]")
{
    char action_id[32];
    TEST_ASSERT_GREATER_THAN(0,
        rlb_action_id_from_counter(action_id, sizeof(action_id), 42));
    TEST_ASSERT_EQUAL_STRING("touch-000000000000002a", action_id);
    TEST_ASSERT_LESS_OR_EQUAL(64, strlen(action_id));
    TEST_ASSERT_EQUAL(-1, rlb_action_id_from_counter(action_id, sizeof(action_id), 0));
}

TEST_CASE("unicode uses a deterministic local fallback", "[layout]")
{
    char output[32];
    const char input[] = "four \xF0\x9F\x8C\x9F stars";
    rlb_text_ascii_fallback(input, output, sizeof(output));
    TEST_ASSERT_EQUAL_STRING("four ? stars", output);
    char tiny[5];
    TEST_ASSERT_EQUAL_UINT32(4, rlb_text_ascii_fallback("abcdefgh", tiny, sizeof(tiny)));
    TEST_ASSERT_EQUAL_STRING("abcd", tiny);

    char long_input[321];
    char long_output[321];
    memset(long_input, 'x', sizeof(long_input) - 1);
    long_input[sizeof(long_input) - 1] = '\0';
    TEST_ASSERT_EQUAL_UINT32(320, rlb_text_ascii_fallback(
        long_input, long_output, sizeof(long_output)));
    TEST_ASSERT_EQUAL_STRING_LEN(long_input, long_output, 320);

    TEST_ASSERT_TRUE(rlb_valid_utf8(input, strlen(input)));
    const char malformed[] = {'x', (char)0xC0, (char)0xAF, '\0'};
    TEST_ASSERT_FALSE(rlb_valid_utf8(malformed, sizeof(malformed) - 1));
}

TEST_CASE("picture and CVC words retain a deterministic visual clue", "[layout]")
{
    rlb_activity_t activity = {
        .present = true,
        .visual_value_count = 2,
    };
    strcpy(activity.visual_kind, "picture_word");
    strcpy(activity.visual_values[0], "\xF0\x9F\x90\xB1");
    strcpy(activity.visual_values[1], "cat");
    char output[96];
    TEST_ASSERT_TRUE(rlb_activity_ascii_visual(
        &activity, output, sizeof(output)));
    TEST_ASSERT_NOT_NULL(strstr(output, "CAT"));
    TEST_ASSERT_NOT_NULL(strstr(output, "o.o"));
    TEST_ASSERT_NULL(strchr(output, '?'));

    strcpy(activity.visual_kind, "cvc_word");
    strcpy(activity.visual_values[1], "dog");
    TEST_ASSERT_TRUE(rlb_activity_ascii_visual(
        &activity, output, sizeof(output)));
    TEST_ASSERT_NOT_NULL(strstr(output, "DOG"));
    TEST_ASSERT_NOT_NULL(strstr(output, "_  _  _"));

    strcpy(activity.visual_values[1], "fox");
    TEST_ASSERT_TRUE(rlb_activity_ascii_visual(
        &activity, output, sizeof(output)));
    TEST_ASSERT_NOT_NULL(strstr(output, "PICTURE"));
    TEST_ASSERT_NOT_NULL(strstr(output, "FOX"));
}

TEST_CASE("all outbound message shapes stay within protocol bounds", "[protocol]")
{
    char output[512];
    int length = rlb_protocol_build_hello(
        output, sizeof(output), "rlb-random-client", "touch");
    TEST_ASSERT_GREATER_THAN(0, length);
    TEST_ASSERT_LESS_THAN(RLB_MAX_MESSAGE_BYTES, length);
    length = rlb_protocol_build_action(
        output, sizeof(output), "touch-0001", INT32_MAX,
        RLB_ACTION_CHOOSE_LESSON, "mixed");
    TEST_ASSERT_GREATER_THAN(0, length);
    TEST_ASSERT_LESS_THAN(RLB_MAX_MESSAGE_BYTES, length);
}

TEST_CASE("USB provisioning parser accepts only strict bounded configuration", "[provision]")
{
    const char *payload =
        "{\"command\":\"provision\",\"wifi_ssid\":\"test-network\","
        "\"wifi_password\":\"password-only-for-unit-test\","
        "\"gateway_host\":\"192.168.1.10\",\"gateway_port\":8443,"
        "\"client_id\":\"rlb-random-test\","
        "\"device_token\":\"abcdefghijklmnopqrstuvwxyz0123456789ABCD\","
        "\"ca_pem\":\"-----BEGIN CERTIFICATE-----\\n"
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789AB"
        "\\n-----END CERTIFICATE-----\\n\",\"mode\":\"touch\"}";
    rlb_device_config_t config;
    TEST_ASSERT_EQUAL(ESP_OK, rlb_provision_parse(
        payload, strlen(payload), &config));
    TEST_ASSERT_TRUE(rlb_config_valid(&config));
    TEST_ASSERT_EQUAL_STRING("192.168.1.10", config.gateway_host);
    TEST_ASSERT_EQUAL(RLB_MODE_TOUCH, config.mode);
    strcpy(config.gateway_host, "100.68.39.16");
    TEST_ASSERT_TRUE(rlb_config_valid(&config));
    strcpy(config.gateway_host, "100.128.0.1");
    TEST_ASSERT_FALSE(rlb_config_valid(&config));
    rlb_config_clear(&config);

    char changed[1024];
    snprintf(changed, sizeof(changed), "%.*s,\"unknown\":true}",
        (int)strlen(payload) - 1, payload);
    TEST_ASSERT_EQUAL(ESP_ERR_INVALID_ARG, rlb_provision_parse(
        changed, strlen(changed), &config));
    TEST_ASSERT_EQUAL(ESP_ERR_INVALID_ARG, rlb_provision_parse(
        payload, RLB_MAX_MESSAGE_BYTES + 4097, &config));
}

void app_main(void)
{
    unity_run_menu();
}
