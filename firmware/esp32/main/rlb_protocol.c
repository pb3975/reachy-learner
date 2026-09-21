#include "rlb_protocol.h"

#include <math.h>
#include <ctype.h>
#include <stdio.h>
#include <string.h>

#include "cJSON.h"

static bool exact_fields(const cJSON *object, const char *const *allowed, size_t count)
{
    if (!cJSON_IsObject(object)) {
        return false;
    }
    bool seen[count];
    memset(seen, 0, sizeof(seen));
    size_t found_count = 0;
    for (const cJSON *item = object->child; item != NULL; item = item->next) {
        int found = -1;
        for (size_t index = 0; index < count; ++index) {
            if (strcmp(item->string, allowed[index]) == 0) {
                found = (int)index;
                break;
            }
        }
        if (found < 0 || seen[found]) {
            return false;
        }
        seen[found] = true;
        ++found_count;
    }
    return found_count == count;
}

static bool integer_in_range(const cJSON *value, int32_t minimum, int32_t maximum, int32_t *output)
{
    if (!cJSON_IsNumber(value) || !isfinite(value->valuedouble) ||
        floor(value->valuedouble) != value->valuedouble ||
        value->valuedouble < minimum || value->valuedouble > maximum) {
        return false;
    }
    *output = (int32_t)value->valuedouble;
    return true;
}

static bool copy_string(const cJSON *value, char *output, size_t size, bool nullable)
{
    if (nullable && cJSON_IsNull(value)) {
        output[0] = '\0';
        return true;
    }
    if (!cJSON_IsString(value) || value->valuestring == NULL) {
        return false;
    }
    const size_t length = strlen(value->valuestring);
    if (length >= size || strchr(value->valuestring, '<') != NULL ||
        strchr(value->valuestring, '>') != NULL ||
        strstr(value->valuestring, "://") != NULL ||
        value->valuestring[0] == '/' ||
        strncmp(value->valuestring, "file:", 5) == 0) {
        return false;
    }
    memcpy(output, value->valuestring, length + 1);
    return true;
}

static int enum_index(const char *value, const char *const *names, size_t count)
{
    if (value == NULL) {
        return -1;
    }
    for (size_t index = 0; index < count; ++index) {
        if (strcmp(value, names[index]) == 0) {
            return (int)index;
        }
    }
    return -1;
}

static bool bounded_token(const cJSON *value, size_t minimum, size_t maximum)
{
    if (!cJSON_IsString(value) || value->valuestring == NULL) {
        return false;
    }
    const size_t length = strlen(value->valuestring);
    if (length < minimum || length > maximum) {
        return false;
    }
    for (size_t index = 0; index < length; ++index) {
        const char character = value->valuestring[index];
        if (!((character >= 'a' && character <= 'z') ||
              (character >= 'A' && character <= 'Z') ||
              (character >= '0' && character <= '9') ||
              strchr("_.:-", character) != NULL)) {
            return false;
        }
    }
    return true;
}

static const char *const FRAME_NAMES[] = {
    "lesson_choice", "question", "hint_feedback", "asl_reference_card",
    "segment_transition", "break", "review", "session_summary",
    "interrupted_error",
};
static const char *const LIFECYCLE_NAMES[] = {
    "idle", "queued", "speaking", "paused", "completed", "interrupted", "error",
};
static const char *const ACTION_NAMES[] = {
    "choose_lesson", "repeat", "hint", "skip", "continue", "confirm_asl", "stop",
};
/* Same order as reachy_learning.progress.models.LESSON_TYPES. */
static const char *const LESSON_NAMES[] = {"math", "phonics", "geography", "asl", "mixed"};
static const char *const DOMAIN_NAMES[] = {"math", "phonics", "geography", "asl"};
static const char *const VISUAL_NAMES[] = {
    "number", "objects", "choice", "equation", "sequence", "letter",
    "letter_sound", "picture_word", "cvc_word", "picture_choice", "place_picture",
    "asl_hand",
};

const char *rlb_action_name(rlb_action_t action)
{
    return action >= 0 && action < (int)(sizeof(ACTION_NAMES) / sizeof(ACTION_NAMES[0]))
               ? ACTION_NAMES[action]
               : "invalid";
}

const char *rlb_frame_kind_name(rlb_frame_kind_t kind)
{
    return kind >= 0 && kind < (int)(sizeof(FRAME_NAMES) / sizeof(FRAME_NAMES[0]))
               ? FRAME_NAMES[kind]
               : "invalid";
}

uint32_t rlb_reconnect_next_ms(uint32_t current_ms)
{
    if (current_ms < 250) {
        return 250;
    }
    return current_ms < 2000 ? current_ms * 2 : 4000;
}

bool rlb_frame_revision_acceptable(
    int32_t displayed_revision, int32_t incoming_revision,
    bool awaiting_full_state)
{
    return incoming_revision >= 0 &&
        (awaiting_full_state || incoming_revision >= displayed_revision);
}

int rlb_action_id_from_counter(char *output, size_t size, uint64_t counter)
{
    if (output == NULL || size == 0 || counter == 0) {
        return -1;
    }
    return snprintf(output, size, "touch-%016llx", (unsigned long long)counter);
}

size_t rlb_text_ascii_fallback(const char *input, char *output, size_t size)
{
    if (input == NULL || output == NULL || size == 0) {
        return 0;
    }
    size_t used = 0;
    bool replaced_sequence = false;
    for (size_t index = 0; input[index] != '\0' && used + 1 < size; ++index) {
        const unsigned char value = (unsigned char)input[index];
        if (value >= 32 && value <= 126) {
            output[used++] = (char)value;
            replaced_sequence = false;
        } else if (value == '\n' || value == '\t') {
            output[used++] = ' ';
            replaced_sequence = false;
        } else if ((value & 0xC0) != 0x80 && !replaced_sequence) {
            output[used++] = '?';
            replaced_sequence = true;
        }
    }
    output[used] = '\0';
    return used;
}

bool rlb_activity_ascii_visual(
    const rlb_activity_t *activity, char *output, size_t size)
{
    if (output == NULL || size == 0) {
        return false;
    }
    output[0] = '\0';
    if (activity == NULL || !activity->present ||
        (strcmp(activity->visual_kind, "picture_word") != 0 &&
         strcmp(activity->visual_kind, "cvc_word") != 0) ||
        activity->visual_value_count < 2) {
        return false;
    }

    char word[32] = "";
    size_t used = 0;
    for (size_t index = 0; activity->visual_values[1][index] != '\0' &&
         used + 1 < sizeof(word); ++index) {
        const unsigned char value =
            (unsigned char)activity->visual_values[1][index];
        if (isalnum(value)) {
            word[used++] = (char)toupper(value);
        }
    }
    word[used] = '\0';
    if (word[0] == '\0') {
        snprintf(word, sizeof(word), "WORD");
    }

    const char *picture = NULL;
    if (strcmp(word, "CAT") == 0) {
        picture = "/\\_/\\\n( o.o )";
    } else if (strcmp(word, "DOG") == 0) {
        picture = "/ \\__\n( o.o )";
    } else if (strcmp(word, "SUN") == 0) {
        picture = "\\  |  /\n-- O --";
    }

    if (strcmp(activity->visual_kind, "cvc_word") == 0) {
        snprintf(output, size, "%s%s%s\n_  _  _",
            picture == NULL ? "PICTURE\n" : picture,
            picture == NULL ? "" : "\n", word);
    } else {
        snprintf(output, size, "%s%s%s",
            picture == NULL ? "PICTURE\n" : picture,
            picture == NULL ? "" : "\n", word);
    }
    return true;
}

bool rlb_valid_utf8(const char *input, size_t length)
{
    if (input == NULL) {
        return false;
    }
    const unsigned char *bytes = (const unsigned char *)input;
    for (size_t index = 0; index < length;) {
        const unsigned char first = bytes[index++];
        if (first <= 0x7F) {
            continue;
        }
        size_t continuation = 0;
        unsigned char second_min = 0x80;
        unsigned char second_max = 0xBF;
        if (first >= 0xC2 && first <= 0xDF) {
            continuation = 1;
        } else if (first >= 0xE0 && first <= 0xEF) {
            continuation = 2;
            if (first == 0xE0) second_min = 0xA0;
            if (first == 0xED) second_max = 0x9F;
        } else if (first >= 0xF0 && first <= 0xF4) {
            continuation = 3;
            if (first == 0xF0) second_min = 0x90;
            if (first == 0xF4) second_max = 0x8F;
        } else {
            return false;
        }
        if (index + continuation > length || bytes[index] < second_min ||
            bytes[index] > second_max) {
            return false;
        }
        ++index;
        for (size_t offset = 1; offset < continuation; ++offset, ++index) {
            if ((bytes[index] & 0xC0) != 0x80) {
                return false;
            }
        }
    }
    return true;
}

static bool parse_activity(const cJSON *value, rlb_activity_t *activity)
{
    memset(activity, 0, sizeof(*activity));
    if (cJSON_IsNull(value)) {
        return true;
    }
    static const char *const fields[] = {
        "domain", "activity_id", "skill", "visual_kind", "visual_values",
        "manual_confirmation", "simulated",
    };
    if (!exact_fields(value, fields, sizeof(fields) / sizeof(fields[0]))) {
        return false;
    }
    const cJSON *domain = cJSON_GetObjectItemCaseSensitive(value, "domain");
    const cJSON *activity_id = cJSON_GetObjectItemCaseSensitive(value, "activity_id");
    const cJSON *skill = cJSON_GetObjectItemCaseSensitive(value, "skill");
    const cJSON *visual_kind = cJSON_GetObjectItemCaseSensitive(value, "visual_kind");
    const cJSON *visual_values = cJSON_GetObjectItemCaseSensitive(value, "visual_values");
    const cJSON *manual = cJSON_GetObjectItemCaseSensitive(value, "manual_confirmation");
    const cJSON *simulated = cJSON_GetObjectItemCaseSensitive(value, "simulated");
    if (domain == NULL || activity_id == NULL || skill == NULL || visual_kind == NULL ||
        !cJSON_IsArray(visual_values) || !cJSON_IsBool(manual) || !cJSON_IsBool(simulated) ||
        cJSON_GetArraySize(visual_values) > RLB_MAX_VISUAL_VALUES) {
        return false;
    }
    if (!cJSON_IsNull(domain) &&
        (!cJSON_IsString(domain) || enum_index(domain->valuestring,
            DOMAIN_NAMES, sizeof(DOMAIN_NAMES) / sizeof(DOMAIN_NAMES[0])) < 0)) {
        return false;
    }
    if (!cJSON_IsNull(visual_kind) &&
        (!cJSON_IsString(visual_kind) || enum_index(visual_kind->valuestring,
            VISUAL_NAMES, sizeof(VISUAL_NAMES) / sizeof(VISUAL_NAMES[0])) < 0)) {
        return false;
    }
    if (!copy_string(domain, activity->domain, sizeof(activity->domain), true) ||
        !copy_string(activity_id, activity->activity_id, sizeof(activity->activity_id), true) ||
        !copy_string(skill, activity->skill, sizeof(activity->skill), true) ||
        !copy_string(visual_kind, activity->visual_kind, sizeof(activity->visual_kind), true)) {
        return false;
    }
    const cJSON *entry = NULL;
    cJSON_ArrayForEach(entry, visual_values) {
        if (!copy_string(entry, activity->visual_values[activity->visual_value_count],
                         sizeof(activity->visual_values[0]), false)) {
            return false;
        }
        ++activity->visual_value_count;
    }
    activity->manual_confirmation = cJSON_IsTrue(manual);
    activity->simulated = cJSON_IsTrue(simulated);
    activity->present = true;
    return true;
}

static bool parse_progress(const cJSON *value, rlb_progress_t *progress)
{
    memset(progress, 0, sizeof(*progress));
    if (cJSON_IsNull(value)) {
        return true;
    }
    static const char *const fields[] = {"label", "current", "total"};
    int32_t current = 0, total = 0;
    if (!exact_fields(value, fields, 3) ||
        !copy_string(cJSON_GetObjectItemCaseSensitive(value, "label"), progress->label,
                     sizeof(progress->label), false) ||
        !integer_in_range(cJSON_GetObjectItemCaseSensitive(value, "current"), 0, 100, &current) ||
        !integer_in_range(cJSON_GetObjectItemCaseSensitive(value, "total"), 0, 100, &total) ||
        (total != 0 && current > total)) {
        return false;
    }
    progress->current = current;
    progress->total = total;
    progress->present = true;
    return true;
}

static bool parse_frame_object(const cJSON *value, rlb_frame_t *frame)
{
    static const char *const fields[] = {
        "revision", "kind", "lifecycle", "spoken_text", "display_text",
        "robot_behavior", "activity", "assets", "progress", "available_lessons",
        "actions", "error",
    };
    memset(frame, 0, sizeof(*frame));
    if (!exact_fields(value, fields, sizeof(fields) / sizeof(fields[0]))) {
        return false;
    }
    const cJSON *kind = cJSON_GetObjectItemCaseSensitive(value, "kind");
    const cJSON *lifecycle = cJSON_GetObjectItemCaseSensitive(value, "lifecycle");
    const cJSON *spoken = cJSON_GetObjectItemCaseSensitive(value, "spoken_text");
    const cJSON *display = cJSON_GetObjectItemCaseSensitive(value, "display_text");
    const cJSON *robot = cJSON_GetObjectItemCaseSensitive(value, "robot_behavior");
    const cJSON *activity = cJSON_GetObjectItemCaseSensitive(value, "activity");
    const cJSON *assets = cJSON_GetObjectItemCaseSensitive(value, "assets");
    const cJSON *progress = cJSON_GetObjectItemCaseSensitive(value, "progress");
    const cJSON *lessons = cJSON_GetObjectItemCaseSensitive(value, "available_lessons");
    const cJSON *actions = cJSON_GetObjectItemCaseSensitive(value, "actions");
    const cJSON *error = cJSON_GetObjectItemCaseSensitive(value, "error");
    const int kind_index = cJSON_IsString(kind) ? enum_index(kind->valuestring, FRAME_NAMES, 9) : -1;
    const int lifecycle_index = cJSON_IsString(lifecycle)
        ? enum_index(lifecycle->valuestring, LIFECYCLE_NAMES, 7) : -1;
    int32_t revision = 0;
    const int robot_index = cJSON_IsString(robot) ? enum_index(robot->valuestring,
        (const char *const[]){"idle", "notice", "listen", "thinking", "success",
            "encourage", "confused", "celebrate", "goodbye"}, 9) : -1;
    if (!integer_in_range(cJSON_GetObjectItemCaseSensitive(value, "revision"), 0, INT32_MAX, &revision) ||
        kind_index < 0 || lifecycle_index < 0 || robot_index < 0 ||
        !copy_string(display, frame->display_text, sizeof(frame->display_text), false) ||
        !copy_string(spoken, frame->spoken_text, sizeof(frame->spoken_text), true) ||
        !parse_activity(activity, &frame->activity) ||
        !parse_progress(progress, &frame->progress) || !cJSON_IsArray(assets) ||
        !cJSON_IsArray(lessons) || !cJSON_IsArray(actions) ||
        cJSON_GetArraySize(assets) > 4 || cJSON_GetArraySize(lessons) > RLB_MAX_LESSONS ||
        cJSON_GetArraySize(actions) > RLB_MAX_ACTIONS ||
        !copy_string(error, frame->error, sizeof(frame->error), true)) {
        return false;
    }
    frame->revision = revision;
    frame->kind = (rlb_frame_kind_t)kind_index;
    frame->lifecycle = (rlb_lifecycle_t)lifecycle_index;
    frame->has_spoken_text = !cJSON_IsNull(spoken);
    frame->has_error = !cJSON_IsNull(error);

    const cJSON *entry = NULL;
    cJSON_ArrayForEach(entry, assets) {
        if (!cJSON_IsString(entry) || strlen(entry->valuestring) != 12 ||
            strncmp(entry->valuestring, "asl_letter_", 11) != 0 ||
            entry->valuestring[11] < 'a' || entry->valuestring[11] > 'z') {
            return false;
        }
        for (size_t old = 0; old < frame->asl_letter_count; ++old) {
            if (frame->asl_letters[old] == entry->valuestring[11]) {
                return false;
            }
        }
        frame->asl_letters[frame->asl_letter_count++] = entry->valuestring[11];
    }
    cJSON_ArrayForEach(entry, lessons) {
        const int index = cJSON_IsString(entry)
            ? enum_index(entry->valuestring, LESSON_NAMES, RLB_MAX_LESSONS) : -1;
        if (index < 0) {
            return false;
        }
        for (size_t old = 0; old < frame->lesson_count; ++old) {
            if (strcmp(frame->lessons[old], entry->valuestring) == 0) {
                return false;
            }
        }
        strcpy(frame->lessons[frame->lesson_count++], entry->valuestring);
    }
    cJSON_ArrayForEach(entry, actions) {
        const int index = cJSON_IsString(entry)
            ? enum_index(entry->valuestring, ACTION_NAMES, 7) : -1;
        if (index < 0) {
            return false;
        }
        for (size_t old = 0; old < frame->action_count; ++old) {
            if (frame->actions[old] == index) {
                return false;
            }
        }
        frame->actions[frame->action_count++] = (rlb_action_t)index;
    }
    return true;
}

static cJSON *parse_root(const char *payload, size_t length)
{
    if (payload == NULL || length == 0 || length > RLB_MAX_MESSAGE_BYTES ||
        !rlb_valid_utf8(payload, length)) {
        return NULL;
    }
    const char *end = NULL;
    cJSON *root = cJSON_ParseWithLengthOpts(payload, length, &end, false);
    if (root == NULL || end != payload + length) {
        cJSON_Delete(root);
        return NULL;
    }
    return root;
}

bool rlb_protocol_parse_frame(
    const char *payload, size_t length, rlb_frame_t *frame,
    char *diagnostic, size_t diagnostic_size)
{
    static const char *const fields[] = {"protocol_version", "type", "full_state", "frame"};
    bool valid = false;
    cJSON *root = parse_root(payload, length);
    if (root != NULL && exact_fields(root, fields, 4)) {
        const cJSON *version = cJSON_GetObjectItemCaseSensitive(root, "protocol_version");
        const cJSON *type = cJSON_GetObjectItemCaseSensitive(root, "type");
        const cJSON *full = cJSON_GetObjectItemCaseSensitive(root, "full_state");
        int32_t parsed_version = 0;
        valid = integer_in_range(version, 1, 1, &parsed_version) &&
                cJSON_IsString(type) && strcmp(type->valuestring, "frame") == 0 &&
                cJSON_IsTrue(full) &&
                parse_frame_object(cJSON_GetObjectItemCaseSensitive(root, "frame"), frame);
    }
    cJSON_Delete(root);
    if (!valid && diagnostic != NULL && diagnostic_size > 0) {
        snprintf(diagnostic, diagnostic_size, "P01 invalid protocol frame");
    }
    return valid;
}

bool rlb_protocol_parse_server_result(
    const char *payload, size_t length, rlb_server_result_t *result)
{
    if (result == NULL) {
        return false;
    }
    memset(result, 0, sizeof(*result));
    cJSON *root = parse_root(payload, length);
    if (root == NULL || !cJSON_IsObject(root)) {
        return false;
    }
    const cJSON *version = cJSON_GetObjectItemCaseSensitive(root, "protocol_version");
    const cJSON *type = cJSON_GetObjectItemCaseSensitive(root, "type");
    int32_t parsed_version = 0;
    if (!integer_in_range(version, 1, 1, &parsed_version) || !cJSON_IsString(type)) {
        cJSON_Delete(root);
        return false;
    }
    static const char *const names[] = {
        "frame", "heartbeat", "heartbeat_ack", "frame_ack_result",
        "action_result", "diagnostic", "error",
    };
    const int index = enum_index(type->valuestring, names, 7);
    result->type = index >= 0 ? (rlb_server_message_type_t)index : RLB_SERVER_UNKNOWN;
    static const char *const frame_fields[] = {
        "protocol_version", "type", "full_state", "frame",
    };
    static const char *const heartbeat_fields[] = {
        "protocol_version", "type", "revision",
    };
    static const char *const heartbeat_ack_fields[] = {
        "protocol_version", "type", "revision", "lifecycle",
    };
    static const char *const frame_ack_fields[] = {
        "protocol_version", "type", "revision", "lifecycle",
        "accepted", "duplicate", "stale",
    };
    static const char *const action_fields[] = {
        "protocol_version", "type", "action_id", "accepted", "duplicate",
        "stale", "revision", "error",
    };
    static const char *const diagnostic_fields[] = {
        "protocol_version", "type", "lifecycle", "detail",
    };
    static const char *const error_fields[] = {
        "protocol_version", "type", "code", "detail",
    };
    bool strict = false;
    switch (result->type) {
    case RLB_SERVER_FRAME:
        strict = exact_fields(root, frame_fields, 4);
        break;
    case RLB_SERVER_HEARTBEAT:
        strict = exact_fields(root, heartbeat_fields, 3);
        break;
    case RLB_SERVER_HEARTBEAT_ACK:
        strict = exact_fields(root, heartbeat_ack_fields, 4);
        break;
    case RLB_SERVER_FRAME_ACK_RESULT:
        strict = exact_fields(root, frame_ack_fields, 7);
        break;
    case RLB_SERVER_ACTION_RESULT:
        strict = exact_fields(root, action_fields, 8);
        break;
    case RLB_SERVER_DIAGNOSTIC:
        strict = exact_fields(root, diagnostic_fields, 4);
        break;
    case RLB_SERVER_ERROR:
        strict = exact_fields(root, error_fields, 4);
        break;
    default:
        strict = false;
    }
    if (!strict) {
        cJSON_Delete(root);
        return false;
    }
    const cJSON *revision = cJSON_GetObjectItemCaseSensitive(root, "revision");
    const bool revision_required = result->type == RLB_SERVER_HEARTBEAT ||
        result->type == RLB_SERVER_HEARTBEAT_ACK ||
        result->type == RLB_SERVER_FRAME_ACK_RESULT ||
        result->type == RLB_SERVER_ACTION_RESULT;
    if ((revision_required && revision == NULL) ||
        (revision != NULL && !integer_in_range(revision, 0, INT32_MAX, &result->revision))) {
        cJSON_Delete(root);
        return false;
    }
    const cJSON *accepted = cJSON_GetObjectItemCaseSensitive(root, "accepted");
    const cJSON *duplicate = cJSON_GetObjectItemCaseSensitive(root, "duplicate");
    const cJSON *stale = cJSON_GetObjectItemCaseSensitive(root, "stale");
    if ((result->type == RLB_SERVER_FRAME_ACK_RESULT ||
         result->type == RLB_SERVER_ACTION_RESULT) &&
        (!cJSON_IsBool(accepted) || !cJSON_IsBool(duplicate) || !cJSON_IsBool(stale))) {
        cJSON_Delete(root);
        return false;
    }
    result->accepted = cJSON_IsTrue(accepted);
    result->duplicate = cJSON_IsTrue(duplicate);
    result->stale = cJSON_IsTrue(stale);
    const cJSON *lifecycle = cJSON_GetObjectItemCaseSensitive(root, "lifecycle");
    if ((result->type == RLB_SERVER_HEARTBEAT_ACK ||
         result->type == RLB_SERVER_FRAME_ACK_RESULT ||
         result->type == RLB_SERVER_DIAGNOSTIC) &&
        (!cJSON_IsString(lifecycle) || enum_index(lifecycle->valuestring,
            (const char *const[]){"disconnected", "connecting", "connected",
                "stale/timed-out", "recovering"}, 5) < 0)) {
        cJSON_Delete(root);
        return false;
    }
    if (result->type == RLB_SERVER_ACTION_RESULT &&
        !bounded_token(cJSON_GetObjectItemCaseSensitive(root, "action_id"), 1, 64)) {
        cJSON_Delete(root);
        return false;
    }
    if (result->type == RLB_SERVER_ERROR &&
        !bounded_token(cJSON_GetObjectItemCaseSensitive(root, "code"), 1, 80)) {
        cJSON_Delete(root);
        return false;
    }
    const cJSON *detail = cJSON_GetObjectItemCaseSensitive(root, "detail");
    if (detail == NULL) {
        detail = cJSON_GetObjectItemCaseSensitive(root, "error");
    }
    const bool detail_required = result->type == RLB_SERVER_DIAGNOSTIC ||
        result->type == RLB_SERVER_ERROR;
    if (cJSON_IsString(detail) && strlen(detail->valuestring) <= 160) {
        snprintf(result->detail, sizeof(result->detail), "%s", detail->valuestring);
    } else if (detail_required || (detail != NULL && !cJSON_IsNull(detail))) {
        cJSON_Delete(root);
        return false;
    }
    cJSON_Delete(root);
    return result->type != RLB_SERVER_UNKNOWN;
}

int rlb_protocol_build_hello(char *output, size_t size, const char *client_id, const char *mode)
{
    return snprintf(output, size,
        "{\"protocol_version\":1,\"type\":\"hello\",\"client_id\":\"%s\",\"mode\":\"%s\"}",
        client_id, mode);
}

int rlb_protocol_build_frame_ack(char *output, size_t size, int32_t revision)
{
    return snprintf(output, size,
        "{\"protocol_version\":1,\"type\":\"frame_ack\",\"revision\":%ld}",
        (long)revision);
}

int rlb_protocol_build_heartbeat(char *output, size_t size, int32_t revision)
{
    return snprintf(output, size,
        "{\"protocol_version\":1,\"type\":\"heartbeat\",\"revision\":%ld}",
        (long)revision);
}

int rlb_protocol_build_action(
    char *output, size_t size, const char *action_id, int32_t revision,
    rlb_action_t action, const char *lesson_type)
{
    if (action == RLB_ACTION_CHOOSE_LESSON) {
        return snprintf(output, size,
            "{\"protocol_version\":1,\"type\":\"action\",\"action_id\":\"%s\",\"revision\":%ld,\"action\":\"choose_lesson\",\"lesson_type\":\"%s\"}",
            action_id, (long)revision, lesson_type);
    }
    return snprintf(output, size,
        "{\"protocol_version\":1,\"type\":\"action\",\"action_id\":\"%s\",\"revision\":%ld,\"action\":\"%s\"}",
        action_id, (long)revision, rlb_action_name(action));
}
