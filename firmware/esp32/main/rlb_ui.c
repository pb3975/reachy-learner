#include "rlb_ui.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bsp/esp-bsp.h"
#include "lvgl.h"

#include "generated/asl_assets.h"
#include "generated/geo_assets.h"
#include "generated/picture_assets.h"

#define RLB_BUTTON_SLOTS 8
/* Two controls per row keep every learner-facing label unwrapped at 20 px
 * while staying well above the 104x54 minimum touch size. */
#define RLB_BUTTON_WIDTH 214
#define RLB_BUTTON_HEIGHT 54
/* Counting stops at fifteen: a fourth picture row does not fit the panel. */
#define RLB_MAX_OBJECT_COUNT 15
#define RLB_COMPACT_OBJECT_ZOOM 160

typedef struct {
    rlb_action_t action;
    char lesson[RLB_LESSON_ID_BYTES];
} button_context_t;

static lv_obj_t *status_label;
static lv_obj_t *kind_label;
static lv_obj_t *visual_panel;
static lv_obj_t *text_label;
static lv_obj_t *progress_bar;
static lv_obj_t *progress_label;
static lv_obj_t *action_panel;
static lv_obj_t *overlay;
static lv_obj_t *overlay_title;
static lv_obj_t *overlay_detail;
static rlb_ui_action_handler_t callback;
static bool touch_enabled = true;
static button_context_t button_contexts[RLB_BUTTON_SLOTS];
static size_t button_count;

#define COLOR_INK lv_color_hex(0x29324F)
#define COLOR_PURPLE lv_color_hex(0x7357D8)
#define COLOR_PURPLE_DARK lv_color_hex(0x403078)
#define COLOR_CORAL lv_color_hex(0xFF776D)
#define COLOR_CORAL_DARK lv_color_hex(0xB84A42)
#define COLOR_MINT lv_color_hex(0xD5F3E6)
#define COLOR_CREAM lv_color_hex(0xFFF9E8)
#define COLOR_WHITE lv_color_hex(0xFFFFFF)
/* World maps: the land base is drawn faintly and the asked region in coral. */
#define COLOR_MAP_LAND lv_color_hex(0xB9C3DC)

/* ---- Learner-facing string tables -----------------------------------------
 * These mirror reachy_learning/display/labels.py exactly (same order as the
 * protocol enums). tests/test_display_labels.py parses this file, so keep one
 * string literal per line and do not rename the arrays. */

/* rlb_frame_kind_t order. */
static const char *const KIND_TITLES[] = {
    "Choose a lesson",
    "Your question",
    "A helpful hint",
    "Make this sign",
    "Next adventure",
    "Wiggle break",
    "Review time",
    "Great work!",
    "Let's pause",
};

/* rlb_action_t order. */
static const char *const ACTION_LABELS[] = {
    "Choose a lesson",
    "Hear it again",
    "Give me a hint",
    "Skip this one",
    "Ready",
    "I made the sign",
    "Stop",
};

/* rlb_lifecycle_t order. */
static const char *const LIFECYCLE_STATUS[] = {
    "Waiting to start",
    "Getting ready",
    "Reachy is speaking",
    "Paused",
    "Your turn",
    "Stopped",
    "Needs a grown-up",
};

static const char *const LESSON_IDS[] = {
    "math",
    "phonics",
    "geography",
    "asl",
    "mixed",
};

static const char *const LESSON_LABELS[] = {
    "Number games",
    "Letter sounds",
    "Map games",
    "Hand letters",
    "Mixed adventure",
};

/* rlb_ui_overlay_t order. */
static const char *const OVERLAY_TITLES[] = {
    "Connecting",
    "Reconnecting",
    "Offline",
    "Connection timed out",
    "USB setup",
    "Let's get help",
    "Paused",
    "Let's pause",
};

static const char *const OVERLAY_DETAILS[] = {
    "Looking for the lesson.",
    "The lesson is safe. Please wait.",
    "The lesson is safe. Please wait.",
    "The lesson is safe. Please wait.",
    "Ask a grown-up to finish setup.",
    "Ask a grown-up to check Reachy.",
    "Reachy will continue soon.",
    "Reachy stopped talking.",
};

#define COUNT_OF(table) (sizeof(table) / sizeof((table)[0]))

static void safe_text(const char *input, char *output, size_t size)
{
    (void)rlb_text_ascii_fallback(input, output, size);
}

static const char *kind_title(rlb_frame_kind_t kind)
{
    return kind >= 0 && kind < (int)COUNT_OF(KIND_TITLES) ? KIND_TITLES[kind] : "Learning time";
}

static const char *action_label(rlb_action_t action)
{
    return action >= 0 && action < (int)COUNT_OF(ACTION_LABELS) ? ACTION_LABELS[action] : "Learning time";
}

static const char *lifecycle_status(rlb_lifecycle_t lifecycle)
{
    return lifecycle >= 0 && lifecycle < (int)COUNT_OF(LIFECYCLE_STATUS)
        ? LIFECYCLE_STATUS[lifecycle] : "Learning time";
}

static const char *lesson_label(const char *lesson)
{
    for (size_t index = 0; index < COUNT_OF(LESSON_IDS); ++index) {
        if (strcmp(LESSON_IDS[index], lesson) == 0) {
            return LESSON_LABELS[index];
        }
    }
    return "Learning time";
}

static void action_clicked(lv_event_t *event)
{
    button_context_t *context = lv_event_get_user_data(event);
    if (callback != NULL && context != NULL) {
        callback(context->action, context->lesson[0] ? context->lesson : NULL);
    }
}

/* Five lesson choices do not fit two per row inside the 128 px action panel,
 * so a lesson-choice frame with more than four lessons uses three narrower
 * buttons per row (still above the 104x54 touch minimum) with the 16 px font,
 * which keeps every lesson label unwrapped. */
#define RLB_BUTTON_WIDTH_NARROW 144
#define RLB_MAX_WIDE_LESSONS 4

static void add_button_sized(rlb_action_t action, const char *label, const char *lesson,
                             int width, const lv_font_t *font);

static void add_button(rlb_action_t action, const char *label, const char *lesson)
{
    add_button_sized(action, label, lesson, RLB_BUTTON_WIDTH, &lv_font_montserrat_20);
}

static void add_button_sized(rlb_action_t action, const char *label, const char *lesson,
                             int width, const lv_font_t *font)
{
    if (button_count >= RLB_BUTTON_SLOTS) {
        return;
    }
    button_context_t *context = &button_contexts[button_count++];
    memset(context, 0, sizeof(*context));
    context->action = action;
    if (lesson != NULL) {
        snprintf(context->lesson, sizeof(context->lesson), "%s", lesson);
    }
    const bool danger = action == RLB_ACTION_STOP;
    lv_obj_t *button = lv_btn_create(action_panel);
    lv_obj_set_size(button, width, RLB_BUTTON_HEIGHT);
    lv_obj_set_style_radius(button, 16, 0);
    lv_obj_set_style_bg_color(button, danger ? COLOR_CORAL : COLOR_PURPLE, 0);
    lv_obj_set_style_bg_color(button, danger ? COLOR_CORAL_DARK : COLOR_PURPLE_DARK, LV_STATE_PRESSED);
    lv_obj_set_style_shadow_width(button, 0, 0);
    lv_obj_add_event_cb(button, action_clicked, LV_EVENT_CLICKED, context);
    lv_obj_t *button_label = lv_label_create(button);
    lv_label_set_text(button_label, label);
    lv_label_set_long_mode(button_label, LV_LABEL_LONG_CLIP);
    lv_obj_set_style_text_font(button_label, font, 0);
    lv_obj_set_style_text_color(button_label, COLOR_WHITE, 0);
    lv_obj_center(button_label);
}

static void render_actions(const rlb_frame_t *frame)
{
    lv_obj_clean(action_panel);
    button_count = 0;
    memset(button_contexts, 0, sizeof(button_contexts));
    if (!touch_enabled) {
        lv_obj_t *label = lv_label_create(action_panel);
        lv_label_set_text(label, "Display only");
        lv_obj_set_style_text_font(label, &lv_font_montserrat_20, 0);
        lv_obj_set_style_text_color(label, COLOR_PURPLE_DARK, 0);
        return;
    }
    for (size_t index = 0; index < frame->action_count; ++index) {
        const rlb_action_t action = frame->actions[index];
        if (action == RLB_ACTION_CHOOSE_LESSON) {
            const bool narrow = frame->lesson_count > RLB_MAX_WIDE_LESSONS;
            for (size_t lesson = 0; lesson < frame->lesson_count; ++lesson) {
                if (narrow) {
                    add_button_sized(action, lesson_label(frame->lessons[lesson]), frame->lessons[lesson],
                                     RLB_BUTTON_WIDTH_NARROW, &lv_font_montserrat_16);
                } else {
                    add_button(action, lesson_label(frame->lessons[lesson]), frame->lessons[lesson]);
                }
            }
        } else {
            add_button(action, action_label(action), NULL);
        }
    }
}

void rlb_ui_set_touch_enabled(bool enabled)
{
    touch_enabled = enabled;
}

static void add_object_dot(int index, int total)
{
    lv_obj_t *dot = lv_obj_create(visual_panel);
    lv_obj_remove_style_all(dot);
    lv_obj_set_size(dot, 34, 34);
    lv_obj_set_style_radius(dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(dot, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(dot, index % 2 == 0 ? COLOR_CORAL : COLOR_PURPLE, 0);
    const int columns = total > 5 ? 5 : total;
    const int rows = (total + columns - 1) / columns;
    const int x = (index % columns - (columns - 1) / 2.0f) * 46;
    const int y = (index / columns - (rows - 1) / 2.0f) * 44;
    lv_obj_align(dot, LV_ALIGN_CENTER, x, y);
}

/* ---- Picture layouts (same pictures and arrangements as the child page) --- */

static lv_obj_t *add_picture(const lv_img_dsc_t *asset, lv_align_t align, int x, int y)
{
    lv_obj_t *image = lv_img_create(visual_panel);
    lv_img_set_src(image, asset);
    lv_obj_align(image, align, x, y);
    return image;
}

static lv_obj_t *add_glyph(lv_obj_t *parent, const char *text, const lv_font_t *font,
                           lv_color_t color, lv_align_t align, int x, int y)
{
    char safe[100];
    safe_text(text, safe, sizeof(safe));
    lv_obj_t *label = lv_label_create(parent);
    lv_label_set_text(label, safe);
    lv_label_set_long_mode(label, LV_LABEL_LONG_CLIP);
    lv_obj_set_style_text_font(label, font, 0);
    lv_obj_set_style_text_color(label, color, 0);
    lv_obj_set_style_text_align(label, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(label, align, x, y);
    return label;
}

static lv_obj_t *add_card(int width, int height, lv_align_t align, int x, int y)
{
    lv_obj_t *card = lv_obj_create(visual_panel);
    lv_obj_remove_style_all(card);
    lv_obj_set_size(card, width, height);
    lv_obj_set_style_radius(card, 18, 0);
    lv_obj_set_style_bg_opa(card, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(card, COLOR_WHITE, 0);
    lv_obj_clear_flag(card, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_align(card, align, x, y);
    return card;
}

/* Count objects: a grid of real pictures, five per row. Counts to ten fit as
 * two rows of 64 px pictures; eleven to fifteen need a third row, which only
 * fits the 448x168 visual panel when the same picture is drawn at 40 px, so
 * those rows are zoomed down rather than clipped. */
static void render_objects(const char *emoji, int count)
{
    if (count < 1) count = 1;
    if (count > RLB_MAX_OBJECT_COUNT) count = RLB_MAX_OBJECT_COUNT;
    const lv_img_dsc_t *asset = rlb_picture_asset(emoji, false);
    if (asset == NULL) {
        for (int index = 0; index < count; ++index) {
            add_object_dot(index, count);
        }
        return;
    }
    const int columns = count > 5 ? 5 : count;
    const int rows = (count + columns - 1) / columns;
    const bool compact = rows > 2;
    const int step_x = compact ? 52 : 82;
    const int step_y = compact ? 50 : 78;
    for (int index = 0; index < count; ++index) {
        const int x = (int)((index % columns - (columns - 1) / 2.0f) * step_x);
        const int y = (int)((index / columns - (rows - 1) / 2.0f) * step_y);
        lv_obj_t *image = add_picture(asset, LV_ALIGN_CENTER, x, y);
        if (compact) {
            /* 160/256 of 64 px is 40 px; the picture stays centred on the same point. */
            lv_img_set_zoom(image, RLB_COMPACT_OBJECT_ZOOM);
        }
    }
}

/* Number identification: one giant glyph. */
static void render_number(const char *value)
{
    add_glyph(visual_panel, value, &lv_font_montserrat_48, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
}

/* Which is larger (two cards with a small "or" between them) and which is the
 * smallest (three narrower cards side by side). */
static void render_choice(const rlb_activity_t *activity)
{
    const size_t count = activity->visual_value_count > 3 ? 3 : activity->visual_value_count;
    if (count <= 2) {
        lv_obj_t *left_card = add_card(150, 124, LV_ALIGN_CENTER, -110, 0);
        add_glyph(left_card, activity->visual_values[0], &lv_font_montserrat_48, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
        add_glyph(visual_panel, "or", &lv_font_montserrat_20, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
        lv_obj_t *right_card = add_card(150, 124, LV_ALIGN_CENTER, 110, 0);
        add_glyph(right_card, activity->visual_values[1], &lv_font_montserrat_48, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
        return;
    }
    static const int OFFSETS[3] = {-150, 0, 150};
    for (size_t index = 0; index < count; ++index) {
        lv_obj_t *card = add_card(126, 124, LV_ALIGN_CENTER, OFFSETS[index], 0);
        add_glyph(card, activity->visual_values[index], &lv_font_montserrat_40, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
    }
}

/* Number patterns: the shown terms, then a question mark for the next one. */
static void render_sequence(const rlb_activity_t *activity)
{
    char line[80] = "";
    for (size_t index = 0; index < activity->visual_value_count && index < 4; ++index) {
        char safe[24];
        safe_text(activity->visual_values[index], safe, sizeof(safe));
        if (line[0] != '\0') {
            strlcat(line, "   ", sizeof(line));
        }
        strlcat(line, safe, sizeof(line));
    }
    strlcat(line, "   ?", sizeof(line));
    add_glyph(visual_panel, line, &lv_font_montserrat_40, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
}

/* Addition and subtraction: big glyphs with the operator between them. */
static void render_equation(const char *left, const char *operator_text, const char *right)
{
    /* The curriculum sends a true minus sign (U+2212); the fonts carry ASCII only. */
    const bool minus = (unsigned char)operator_text[0] == 0xE2 &&
        (unsigned char)operator_text[1] == 0x88 && (unsigned char)operator_text[2] == 0x92;
    char line[64];
    char safe_left[24];
    char safe_right[24];
    safe_text(left, safe_left, sizeof(safe_left));
    safe_text(right, safe_right, sizeof(safe_right));
    snprintf(line, sizeof(line), "%s %s %s", safe_left, minus ? "-" : (operator_text[0] == '+' ? "+" : "?"), safe_right);
    add_glyph(visual_panel, line, &lv_font_montserrat_48, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
}

/* Letter recognition and letter sounds: a letter card, plus the example picture when known. */
static void render_letter_card(const char *letter, const char *example_word)
{
    const lv_img_dsc_t *picture = example_word != NULL ? rlb_picture_for_word(example_word, true) : NULL;
    if (picture == NULL) {
        lv_obj_t *card = add_card(140, 140, LV_ALIGN_CENTER, 0, 0);
        add_glyph(card, letter, &lv_font_montserrat_48, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
        return;
    }
    lv_obj_t *card = add_card(140, 140, LV_ALIGN_CENTER, -110, 0);
    add_glyph(card, letter, &lv_font_montserrat_48, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
    add_picture(picture, LV_ALIGN_CENTER, 100, 0);
}

/* Beginning sounds (picture + word) and CVC spelling (picture + blanks). */
static bool render_picture_word(const char *emoji, const char *word, bool blanks)
{
    const lv_img_dsc_t *picture = rlb_picture_asset(emoji, true);
    if (picture == NULL) {
        return false;
    }
    add_picture(picture, LV_ALIGN_CENTER, -110, 0);
    char text[64];
    if (blanks) {
        size_t letters = 0;
        for (size_t index = 0; word[index] != '\0' && letters < 8; ++index) {
            if (isalnum((unsigned char)word[index])) {
                ++letters;
            }
        }
        if (letters == 0) letters = 3;
        size_t used = 0;
        for (size_t index = 0; index < letters && used + 3 < sizeof(text); ++index) {
            if (index > 0) text[used++] = ' ';
            text[used++] = '_';
        }
        text[used] = '\0';
    } else {
        snprintf(text, sizeof(text), "%s", word);
    }
    add_glyph(visual_panel, text, &lv_font_montserrat_40, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 100, 0);
    return true;
}

/* Geography pictures: an outline mask, a world map with a highlighted region,
 * or a palette image (flag, landmark photo), centred on (x, y). Returns false
 * when the board has no picture of that name so the caller can still draw
 * the choice cards. */
static bool draw_geo_picture(const char *name, int x, int y)
{
    const rlb_geo_picture_t *picture = rlb_geo_picture(name);
    if (picture == NULL) {
        return false;
    }
    if (picture->kind == RLB_GEO_MAP && picture->base != NULL) {
        lv_obj_t *base = add_picture(picture->base, LV_ALIGN_CENTER, x, y);
        lv_obj_set_style_img_recolor(base, COLOR_MAP_LAND, 0);
        lv_obj_set_style_img_recolor_opa(base, LV_OPA_COVER, 0);
        lv_obj_t *region = add_picture(picture->image, LV_ALIGN_CENTER, x, y);
        lv_obj_set_style_img_recolor(region, COLOR_CORAL, 0);
        lv_obj_set_style_img_recolor_opa(region, LV_OPA_COVER, 0);
        return true;
    }
    lv_obj_t *image = add_picture(picture->image, LV_ALIGN_CENTER, x, y);
    if (picture->kind != RLB_GEO_IMAGE) {
        lv_obj_set_style_img_recolor(image, COLOR_PURPLE_DARK, 0);
        lv_obj_set_style_img_recolor_opa(image, LV_OPA_COVER, 0);
    }
    return true;
}

/* Picture with named choices: the picture on the left, two or three choice
 * cards stacked on the right with the names exactly as the prompt says them.
 * The cards are labels, not buttons: the child answers by voice or on the
 * child page, so the board never sends an answer. */
static void render_picture_choice(const rlb_activity_t *activity)
{
    const size_t choices = activity->visual_value_count > 4 ? 3 : activity->visual_value_count - 1;
    draw_geo_picture(activity->visual_values[0], -150, 0);
    static const int TWO[2] = {-30, 30};
    static const int THREE[3] = {-50, 0, 50};
    for (size_t index = 0; index < choices; ++index) {
        const int y = choices == 2 ? TWO[index] : THREE[index];
        lv_obj_t *card = add_card(236, choices == 2 ? 52 : 44, LV_ALIGN_CENTER, 92, y);
        add_glyph(card, activity->visual_values[index + 1], &lv_font_montserrat_20, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 0, 0);
    }
}

/* A flag or outline with the place's name beside it (spoken capital naming). */
static void render_place_picture(const rlb_activity_t *activity)
{
    draw_geo_picture(activity->visual_values[0], -120, 0);
    add_glyph(visual_panel, activity->visual_values[1], &lv_font_montserrat_28, COLOR_PURPLE_DARK, LV_ALIGN_CENTER, 100, 0);
}

static bool render_activity_layout(const rlb_activity_t *activity)
{
    const char *kind = activity->visual_kind;
    const size_t count = activity->visual_value_count;
    if (strcmp(kind, "objects") == 0 && count >= 2) {
        render_objects(activity->visual_values[0], atoi(activity->visual_values[1]));
        return true;
    }
    if (strcmp(kind, "number") == 0 && count >= 1) {
        render_number(activity->visual_values[0]);
        return true;
    }
    if (strcmp(kind, "choice") == 0 && count >= 2) {
        render_choice(activity);
        return true;
    }
    if (strcmp(kind, "sequence") == 0 && count >= 2) {
        render_sequence(activity);
        return true;
    }
    if (strcmp(kind, "equation") == 0 && count >= 3) {
        render_equation(activity->visual_values[0], activity->visual_values[1], activity->visual_values[2]);
        return true;
    }
    if (strcmp(kind, "letter") == 0 && count >= 1) {
        render_letter_card(activity->visual_values[0], NULL);
        return true;
    }
    if (strcmp(kind, "letter_sound") == 0 && count >= 2) {
        render_letter_card(activity->visual_values[0], activity->visual_values[1]);
        return true;
    }
    if (strcmp(kind, "picture_word") == 0 && count >= 2) {
        return render_picture_word(activity->visual_values[0], activity->visual_values[1], false);
    }
    if (strcmp(kind, "cvc_word") == 0 && count >= 2) {
        return render_picture_word(activity->visual_values[0], activity->visual_values[1], true);
    }
    if (strcmp(kind, "picture_choice") == 0 && count >= 3) {
        render_picture_choice(activity);
        return true;
    }
    if (strcmp(kind, "place_picture") == 0 && count >= 2) {
        render_place_picture(activity);
        return true;
    }
    return false;
}

static void render_visual(const rlb_frame_t *frame)
{
    lv_obj_clean(visual_panel);
    if (frame->kind == RLB_FRAME_ASL_REFERENCE_CARD && frame->asl_letter_count > 0) {
        const lv_img_dsc_t *asset = rlb_asl_asset(frame->asl_letters[0]);
        if (asset != NULL) {
            lv_obj_t *image = lv_img_create(visual_panel);
            lv_img_set_src(image, asset);
            lv_obj_set_style_img_recolor(image, COLOR_INK, 0);
            lv_obj_set_style_img_recolor_opa(image, LV_OPA_COVER, 0);
            lv_obj_center(image);
            return;
        }
    }
    if (frame->activity.present && render_activity_layout(&frame->activity)) {
        return;
    }
    char visual[256] = "";
    if (frame->activity.present) {
        if (!rlb_activity_ascii_visual(
                &frame->activity, visual, sizeof(visual))) {
            for (size_t index = 0; index < frame->activity.visual_value_count; ++index) {
                char safe[100];
                safe_text(frame->activity.visual_values[index], safe, sizeof(safe));
                if (safe[0] == '?' && safe[1] == '\0') {
                    continue;
                }
                if (visual[0] != '\0') {
                    strlcat(visual, "   ", sizeof(visual));
                }
                strlcat(visual, safe, sizeof(visual));
            }
        }
    }
    if (visual[0] == '\0') {
        snprintf(visual, sizeof(visual), "%s",
            frame->kind == RLB_FRAME_BREAK ? "Wiggle!" :
            frame->kind == RLB_FRAME_SESSION_SUMMARY ? "Hooray!" : "Ready");
    }
    lv_obj_t *label = lv_label_create(visual_panel);
    lv_label_set_text(label, visual);
    lv_label_set_long_mode(label, LV_LABEL_LONG_WRAP);
    lv_obj_set_width(label, 420);
    lv_obj_set_style_text_align(label, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_color(label, COLOR_PURPLE_DARK, 0);
    lv_obj_set_style_text_font(label, &lv_font_montserrat_40, 0);
    lv_obj_center(label);
}

static void show_overlay(const char *title, const char *detail)
{
    lv_label_set_text(overlay_title, title);
    lv_label_set_text(overlay_detail, detail);
    lv_obj_clear_flag(overlay, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(overlay);
}

esp_err_t rlb_ui_init(rlb_ui_action_handler_t action_handler)
{
    callback = action_handler;
    if (!bsp_display_lock(1000)) {
        return ESP_ERR_TIMEOUT;
    }
    lv_obj_t *screen = lv_scr_act();
    lv_obj_set_style_bg_color(screen, COLOR_CREAM, 0);
    lv_obj_set_style_pad_all(screen, 0, 0);
    lv_obj_clear_flag(screen, LV_OBJ_FLAG_SCROLLABLE);

    status_label = lv_label_create(screen);
    lv_obj_set_size(status_label, 440, 28);
    lv_obj_align(status_label, LV_ALIGN_TOP_MID, 0, 8);
    lv_label_set_long_mode(status_label, LV_LABEL_LONG_CLIP);
    lv_obj_set_style_text_align(status_label, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(status_label, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_color(status_label, COLOR_PURPLE_DARK, 0);
    lv_label_set_text(status_label, LIFECYCLE_STATUS[RLB_LIFECYCLE_IDLE]);

    kind_label = lv_label_create(screen);
    lv_obj_set_size(kind_label, 440, 38);
    lv_obj_align(kind_label, LV_ALIGN_TOP_MID, 0, 36);
    lv_label_set_long_mode(kind_label, LV_LABEL_LONG_CLIP);
    lv_obj_set_style_text_align(kind_label, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(kind_label, &lv_font_montserrat_28, 0);
    lv_obj_set_style_text_color(kind_label, COLOR_INK, 0);
    lv_label_set_text(kind_label, KIND_TITLES[RLB_FRAME_LESSON_CHOICE]);

    visual_panel = lv_obj_create(screen);
    lv_obj_set_size(visual_panel, 448, 168);
    lv_obj_align(visual_panel, LV_ALIGN_TOP_MID, 0, 74);
    lv_obj_set_style_bg_color(visual_panel, COLOR_MINT, 0);
    lv_obj_set_style_border_width(visual_panel, 0, 0);
    lv_obj_set_style_radius(visual_panel, 22, 0);
    lv_obj_set_style_pad_all(visual_panel, 6, 0);
    lv_obj_clear_flag(visual_panel, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *text_panel = lv_obj_create(screen);
    lv_obj_set_size(text_panel, 448, 72);
    lv_obj_align(text_panel, LV_ALIGN_TOP_MID, 0, 248);
    lv_obj_set_style_bg_color(text_panel, COLOR_WHITE, 0);
    lv_obj_set_style_border_width(text_panel, 0, 0);
    lv_obj_set_style_radius(text_panel, 18, 0);
    lv_obj_set_scroll_dir(text_panel, LV_DIR_VER);
    text_label = lv_label_create(text_panel);
    lv_label_set_long_mode(text_label, LV_LABEL_LONG_WRAP);
    lv_obj_set_width(text_label, 410);
    lv_obj_set_style_text_font(text_label, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(text_label, COLOR_INK, 0);
    lv_obj_set_style_text_align(text_label, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(text_label, LV_ALIGN_TOP_MID, 0, 0);

    progress_bar = lv_bar_create(screen);
    lv_obj_set_size(progress_bar, 270, 12);
    lv_obj_align(progress_bar, LV_ALIGN_TOP_LEFT, 20, 325);
    lv_obj_set_style_bg_color(progress_bar, COLOR_PURPLE, LV_PART_INDICATOR);
    lv_bar_set_range(progress_bar, 0, 100);
    progress_label = lv_label_create(screen);
    lv_obj_set_size(progress_label, 160, 24);
    lv_obj_align(progress_label, LV_ALIGN_TOP_RIGHT, -18, 320);
    lv_label_set_long_mode(progress_label, LV_LABEL_LONG_CLIP);
    lv_obj_set_style_text_align(progress_label, LV_TEXT_ALIGN_RIGHT, 0);
    lv_obj_set_style_text_font(progress_label, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_color(progress_label, COLOR_PURPLE_DARK, 0);

    action_panel = lv_obj_create(screen);
    lv_obj_set_size(action_panel, 460, 128);
    lv_obj_align(action_panel, LV_ALIGN_BOTTOM_MID, 0, -6);
    lv_obj_set_style_bg_opa(action_panel, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(action_panel, 0, 0);
    lv_obj_set_style_pad_all(action_panel, 5, 0);
    lv_obj_set_style_pad_row(action_panel, 8, 0);
    lv_obj_set_style_pad_column(action_panel, 8, 0);
    lv_obj_clear_flag(action_panel, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_flex_flow(action_panel, LV_FLEX_FLOW_ROW_WRAP);
    lv_obj_set_flex_align(action_panel, LV_FLEX_ALIGN_CENTER,
        LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);

    /* The overlay card sits above the visual and text panels and below the
     * action row, so enabled controls stay reachable while it is shown. */
    overlay = lv_obj_create(screen);
    lv_obj_set_size(overlay, 430, 220);
    lv_obj_align(overlay, LV_ALIGN_TOP_MID, 0, 118);
    lv_obj_set_style_bg_color(overlay, COLOR_WHITE, 0);
    lv_obj_set_style_bg_opa(overlay, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(overlay, 24, 0);
    lv_obj_set_style_border_color(overlay, COLOR_PURPLE, 0);
    lv_obj_set_style_border_width(overlay, 4, 0);
    lv_obj_clear_flag(overlay, LV_OBJ_FLAG_SCROLLABLE);
    overlay_title = lv_label_create(overlay);
    lv_obj_set_width(overlay_title, 380);
    lv_obj_align(overlay_title, LV_ALIGN_TOP_MID, 0, 22);
    lv_label_set_long_mode(overlay_title, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_align(overlay_title, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(overlay_title, &lv_font_montserrat_28, 0);
    lv_obj_set_style_text_color(overlay_title, COLOR_INK, 0);
    overlay_detail = lv_label_create(overlay);
    lv_label_set_long_mode(overlay_detail, LV_LABEL_LONG_WRAP);
    lv_obj_set_width(overlay_detail, 370);
    lv_obj_align(overlay_detail, LV_ALIGN_CENTER, 0, 30);
    lv_obj_set_style_text_align(overlay_detail, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(overlay_detail, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(overlay_detail, COLOR_INK, 0);
    show_overlay(OVERLAY_TITLES[RLB_UI_OVERLAY_CONNECTING], OVERLAY_DETAILS[RLB_UI_OVERLAY_CONNECTING]);
    bsp_display_unlock();
    return ESP_OK;
}

esp_err_t rlb_ui_render(const rlb_frame_t *frame)
{
    if (frame == NULL || !bsp_display_lock(1000)) {
        return ESP_ERR_TIMEOUT;
    }
    lv_label_set_text(kind_label, kind_title(frame->kind));
    lv_label_set_text(status_label, lifecycle_status(frame->lifecycle));
    char text[RLB_MAX_TEXT_BYTES + 1];
    safe_text(frame->display_text, text, sizeof(text));
    lv_label_set_text(text_label, text);
    render_visual(frame);
    if (frame->progress.present) {
        const int percent = frame->progress.total > 0
            ? frame->progress.current * 100 / frame->progress.total : 0;
        lv_bar_set_value(progress_bar, percent, LV_ANIM_ON);
        char label[200];
        char safe_label[160];
        safe_text(frame->progress.label, safe_label, sizeof(safe_label));
        snprintf(label, sizeof(label), "%s %d/%d", safe_label,
            frame->progress.current, frame->progress.total);
        lv_label_set_text(progress_label, label);
        lv_obj_clear_flag(progress_bar, LV_OBJ_FLAG_HIDDEN);
        lv_obj_clear_flag(progress_label, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(progress_bar, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(progress_label, LV_OBJ_FLAG_HIDDEN);
    }
    render_actions(frame);
    if (frame->lifecycle == RLB_LIFECYCLE_PAUSED) {
        show_overlay(OVERLAY_TITLES[RLB_UI_OVERLAY_PAUSED], OVERLAY_DETAILS[RLB_UI_OVERLAY_PAUSED]);
    } else if (frame->lifecycle == RLB_LIFECYCLE_ERROR) {
        char safe_error[RLB_MAX_ERROR_BYTES + 1];
        safe_text(frame->has_error ? frame->error : OVERLAY_DETAILS[RLB_UI_OVERLAY_NEEDS_ATTENTION],
            safe_error, sizeof(safe_error));
        show_overlay(OVERLAY_TITLES[RLB_UI_OVERLAY_NEEDS_ATTENTION], safe_error);
    } else if (frame->lifecycle == RLB_LIFECYCLE_INTERRUPTED ||
               frame->kind == RLB_FRAME_INTERRUPTED_ERROR) {
        char safe_error[RLB_MAX_ERROR_BYTES + 1];
        safe_text(frame->has_error ? frame->error : OVERLAY_DETAILS[RLB_UI_OVERLAY_STOPPED],
            safe_error, sizeof(safe_error));
        show_overlay(OVERLAY_TITLES[RLB_UI_OVERLAY_STOPPED], safe_error);
    } else {
        lv_obj_add_flag(overlay, LV_OBJ_FLAG_HIDDEN);
    }
    bsp_display_unlock();
    return ESP_OK;
}

void rlb_ui_overlay(rlb_ui_overlay_t kind, const char *code)
{
    if (kind < 0 || kind >= (int)COUNT_OF(OVERLAY_TITLES) || !bsp_display_lock(250)) {
        return;
    }
    char detail[160];
    char safe_code[64] = "";
    if (code != NULL && code[0] != '\0') {
        safe_text(code, safe_code, sizeof(safe_code));
    }
    if (safe_code[0] != '\0') {
        snprintf(detail, sizeof(detail), "%s Code %s", OVERLAY_DETAILS[kind], safe_code);
    } else {
        snprintf(detail, sizeof(detail), "%s", OVERLAY_DETAILS[kind]);
    }
    lv_label_set_text(status_label, OVERLAY_TITLES[kind]);
    show_overlay(OVERLAY_TITLES[kind], detail);
    bsp_display_unlock();
}

void rlb_ui_status(const char *status)
{
    if (!bsp_display_lock(250)) {
        return;
    }
    char safe_status[96];
    safe_text(status == NULL ? OVERLAY_TITLES[RLB_UI_OVERLAY_OFFLINE] : status,
        safe_status, sizeof(safe_status));
    lv_label_set_text(status_label, safe_status);
    lv_obj_add_flag(overlay, LV_OBJ_FLAG_HIDDEN);
    bsp_display_unlock();
}

void rlb_ui_setup_message(const char *title, const char *detail)
{
    if (!bsp_display_lock(250)) {
        return;
    }
    char safe_title[64];
    char safe_detail[160];
    safe_text(title == NULL ? OVERLAY_TITLES[RLB_UI_OVERLAY_SETUP] : title,
        safe_title, sizeof(safe_title));
    safe_text(detail == NULL ? OVERLAY_DETAILS[RLB_UI_OVERLAY_SETUP] : detail,
        safe_detail, sizeof(safe_detail));
    lv_label_set_text(status_label, safe_title);
    show_overlay(safe_title, safe_detail);
    bsp_display_unlock();
}

void rlb_ui_action_result(bool accepted, bool duplicate, bool stale, const char *detail)
{
    if (!bsp_display_lock(250)) {
        return;
    }
    const char *message = accepted ? "Got it!" :
        duplicate ? "Already got it" : stale ? "Screen changed. Try again" :
        (detail != NULL && detail[0] != '\0' ? "Not right now" : "Please wait");
    lv_label_set_text(status_label, message);
    bsp_display_unlock();
}
