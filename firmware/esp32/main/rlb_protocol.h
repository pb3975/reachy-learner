#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define RLB_PROTOCOL_VERSION 1
#define RLB_MAX_MESSAGE_BYTES 4096
#define RLB_MAX_TEXT_BYTES 1280
#define RLB_MAX_ERROR_BYTES 640
#define RLB_MAX_ACTIONS 7
#define RLB_MAX_VISUAL_VALUES 8
/* Protocol v1 addition (geography): five lesson IDs, the longest being
 * "geography" (9 characters plus the terminator). */
#define RLB_MAX_LESSONS 5
#define RLB_LESSON_ID_BYTES 12

typedef enum {
    RLB_FRAME_LESSON_CHOICE,
    RLB_FRAME_QUESTION,
    RLB_FRAME_HINT_FEEDBACK,
    RLB_FRAME_ASL_REFERENCE_CARD,
    RLB_FRAME_SEGMENT_TRANSITION,
    RLB_FRAME_BREAK,
    RLB_FRAME_REVIEW,
    RLB_FRAME_SESSION_SUMMARY,
    RLB_FRAME_INTERRUPTED_ERROR,
} rlb_frame_kind_t;

typedef enum {
    RLB_LIFECYCLE_IDLE,
    RLB_LIFECYCLE_QUEUED,
    RLB_LIFECYCLE_SPEAKING,
    RLB_LIFECYCLE_PAUSED,
    RLB_LIFECYCLE_COMPLETED,
    RLB_LIFECYCLE_INTERRUPTED,
    RLB_LIFECYCLE_ERROR,
} rlb_lifecycle_t;

typedef enum {
    RLB_ACTION_CHOOSE_LESSON,
    RLB_ACTION_REPEAT,
    RLB_ACTION_HINT,
    RLB_ACTION_SKIP,
    RLB_ACTION_CONTINUE,
    RLB_ACTION_CONFIRM_ASL,
    RLB_ACTION_STOP,
} rlb_action_t;

typedef struct {
    bool present;
    char domain[RLB_LESSON_ID_BYTES];
    char activity_id[81];
    char skill[81];
    char visual_kind[17];
    char visual_values[RLB_MAX_VISUAL_VALUES][97];
    size_t visual_value_count;
    bool manual_confirmation;
    bool simulated;
} rlb_activity_t;

typedef struct {
    bool present;
    char label[193];
    int current;
    int total;
} rlb_progress_t;

typedef struct {
    int32_t revision;
    rlb_frame_kind_t kind;
    rlb_lifecycle_t lifecycle;
    char display_text[RLB_MAX_TEXT_BYTES + 1];
    char spoken_text[RLB_MAX_TEXT_BYTES + 1];
    bool has_spoken_text;
    rlb_activity_t activity;
    rlb_progress_t progress;
    char asl_letters[4];
    size_t asl_letter_count;
    char lessons[RLB_MAX_LESSONS][RLB_LESSON_ID_BYTES];
    size_t lesson_count;
    rlb_action_t actions[RLB_MAX_ACTIONS];
    size_t action_count;
    char error[RLB_MAX_ERROR_BYTES + 1];
    bool has_error;
} rlb_frame_t;

typedef enum {
    RLB_SERVER_FRAME,
    RLB_SERVER_HEARTBEAT,
    RLB_SERVER_HEARTBEAT_ACK,
    RLB_SERVER_FRAME_ACK_RESULT,
    RLB_SERVER_ACTION_RESULT,
    RLB_SERVER_DIAGNOSTIC,
    RLB_SERVER_ERROR,
    RLB_SERVER_UNKNOWN,
} rlb_server_message_type_t;

typedef struct {
    rlb_server_message_type_t type;
    int32_t revision;
    bool accepted;
    bool duplicate;
    bool stale;
    char detail[161];
} rlb_server_result_t;

bool rlb_protocol_parse_frame(
    const char *payload, size_t length, rlb_frame_t *frame,
    char *diagnostic, size_t diagnostic_size);
bool rlb_protocol_parse_server_result(
    const char *payload, size_t length, rlb_server_result_t *result);
int rlb_protocol_build_hello(
    char *output, size_t size, const char *client_id, const char *mode);
int rlb_protocol_build_frame_ack(char *output, size_t size, int32_t revision);
int rlb_protocol_build_heartbeat(char *output, size_t size, int32_t revision);
int rlb_protocol_build_action(
    char *output, size_t size, const char *action_id, int32_t revision,
    rlb_action_t action, const char *lesson_type);
const char *rlb_action_name(rlb_action_t action);
const char *rlb_frame_kind_name(rlb_frame_kind_t kind);
uint32_t rlb_reconnect_next_ms(uint32_t current_ms);
bool rlb_frame_revision_acceptable(
    int32_t displayed_revision, int32_t incoming_revision,
    bool awaiting_full_state);
int rlb_action_id_from_counter(char *output, size_t size, uint64_t counter);
size_t rlb_text_ascii_fallback(const char *input, char *output, size_t size);
bool rlb_activity_ascii_visual(
    const rlb_activity_t *activity, char *output, size_t size);
bool rlb_valid_utf8(const char *input, size_t length);
