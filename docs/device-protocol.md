# Child device protocol v1

This protocol mirrors one complete, deterministic lesson/presentation state to the laptop emulator and, later, an LVGL client on the Waveshare `ESP32-S3-Touch-LCD-4` (SKU `28154`). It is not a browser protocol: frames contain compact text, small learner-safe visuals, named behavior and local asset IDs. They never contain HTML, DOM state, URLs, filesystem paths, event logs, answers, audio/video, or a lesson snapshot.

The emulator transport is a same-origin loopback WebSocket at `/ws/device`.
The main server remains bound to `127.0.0.1` by default and accepts that
transport only when `REACHY_BUDDY_DISPLAY=emulator`.

The physical board uses a second ASGI listener created only when
`REACHY_BUDDY_PHYSICAL_GATEWAY_ENABLED=true`. Its bind host must be one explicit
RFC1918 IPv4 address, or an RFC6598 address for temporary guest-network testing;
wildcards, loopback, names, public addresses, and missing
TLS/credential files fail configuration. This listener exposes only
`GET /health` and `WSS /ws/device`; child, parent, API, export, diagnostics,
OpenAPI and static routes do not exist on it. Uvicorn bounds WebSocket messages
to 4096 bytes before the shared protocol parser applies the same strict schema
used by the emulator.

The WSS client pins a locally generated CA and sends `Authorization: Bearer …`
in the upgrade header. Credentials in URLs are rejected. The server retains
only SHA-256 token digests in a mode-600 file outside Git and binds each digest
to one random, non-identifying client ID. The raw device token and CA are
provisioned over USB into NVS; they are never firmware constants.

## Envelope and limits

Every client and server message is one UTF-8 JSON object no larger than **4096 bytes**. Unknown fields, unknown message types, malformed JSON, coerced revision values, and unsupported protocol versions are rejected. Version 1 uses integer presentation revisions from `0` through `2147483647`; `0` is the initial lesson-choice frame and subsequent values are monotonic canonical presentation revisions.

| Field | Limit / rule |
|---|---|
| `protocol_version` | integer literal `1` |
| spoken/display text | nullable spoken text; display text required; each at most 320 characters; no HTML markup |
| error detail | nullable, at most 160 characters |
| client/action/activity/skill IDs | restricted token characters; client/action IDs at most 64 characters, activity/skill IDs at most 80 |
| visual values | at most 8 strings, each at most 24 characters |
| assets | at most 4 unique IDs matching `asl_letter_a` through `asl_letter_z` |
| lesson choices | at most the five known lesson IDs (`math`, `phonics`, `geography`, `asl`, `mixed`), unique |
| actions | at most 7 unique allowlisted actions |
| progress | label at most 48 characters; counts from 0–100; current may not exceed a nonzero total |

The server frame envelope is always a full state:

```json
{
  "protocol_version": 1,
  "type": "frame",
  "full_state": true,
  "frame": {
    "revision": 18,
    "kind": "question",
    "lifecycle": "completed",
    "spoken_text": "How many stars are there?",
    "display_text": "How many stars are there?",
    "robot_behavior": "listen",
    "activity": {
      "domain": "math",
      "activity_id": "math-0002",
      "skill": "counting",
      "visual_kind": "objects",
      "visual_values": ["⭐", "4"],
      "manual_confirmation": false,
      "simulated": false
    },
    "assets": [],
    "progress": null,
    "available_lessons": [],
    "actions": ["repeat", "skip", "hint", "stop"],
    "error": null
  }
}
```

An ASL reference uses a local ID, not a path or URL:

```json
{
  "revision": 23,
  "kind": "asl_reference_card",
  "lifecycle": "completed",
  "spoken_text": "This is the letter A. Make your hand look like the picture. Try it!",
  "display_text": "This is the letter A. Make your hand look like the picture. Try it!",
  "robot_behavior": "listen",
  "activity": {
    "domain": "asl",
    "activity_id": "asl-fingerspelling-a",
    "skill": "fingerspelling",
    "visual_kind": "asl_hand",
    "visual_values": ["A", "static"],
    "manual_confirmation": true,
    "simulated": false
  },
  "assets": ["asl_letter_a"],
  "progress": null,
  "available_lessons": [],
  "actions": ["repeat", "skip", "confirm_asl", "stop"],
  "error": null
}
```

## Activity visual kinds

`activity.domain` is one of `math`, `phonics`, `geography`, or `asl`.
`activity.visual_kind` names the layout a scored question wants; every surface
(child page, laptop emulator, ESP32 firmware) draws the same one from the same
`visual_values`. Adding a kind is a compatible addition inside protocol
version 1: a client that does not know a kind falls back to its ASCII/plain
rendering, so an older display stays usable.

| Visual kind | Values | Rendering |
|---|---|---|
| `number` | one number | one large glyph |
| `objects` | picture, count | a grid of that picture, five per row; counts of 1–10 use two rows of 64 px pictures and 11–15 a third row at 40 px |
| `choice` | two or three numbers | two cards with "or" between them, or three narrower cards side by side |
| `equation` | left, operator, right | one large line; the curriculum's U+2212 minus is drawn as ASCII `-` |
| `sequence` | the shown terms of a pattern | the terms then a question mark for the next one |
| `letter` | one letter | a letter card |
| `letter_sound` | letter, example word | a letter card beside the example word's picture |
| `picture_word` | picture, word | the picture beside the word |
| `cvc_word` | picture, word, blank count | the picture beside one blank per letter |
| `picture_choice` | picture name, then two or three choice names | a geography picture (state outline, flag, world map with the asked region highlighted, or landmark photo) on the left and one card per choice on the right, in the order the prompt says them |
| `place_picture` | picture name, place name | a flag or state outline beside the place's name (spoken capital naming) |
| `asl_hand` | letter, movement kind | the local ASL asset named by `assets[0]` |

Geography picture names are local asset identifiers (`state-texas`,
`flag-japan`, `map-africa`, `landmark-egypt`), never paths or URLs: the child
page resolves them under its own static directory and the firmware looks them
up in its embedded table (`generated/geo_assets.c`, built from
`firmware/esp32/assets/GEOGRAPHY_PROVENANCE.json`). A display without that
picture still draws the choice cards. The choice cards are labels: the board
sends no answer action, the child answers by voice or on the child page.

The geography domain, the five-lesson cap, and these two visual kinds are the
v1 additions made on 2026-09-05; the server validation, the emulator, the
firmware parser and string tables, this document, and the label tests changed
together and the board was reflashed.

Counting stops at fifteen because a fourth picture row does not fit the
480×480 panel's 448×168 visual area legibly. The curriculum enforces the cap
(`MAX_PICTURE_COUNT`) and the firmware clamps again on arrival.

## Frame kinds and lifecycle

Frame kinds are `lesson_choice`, `question`, `hint_feedback`, `asl_reference_card`, `segment_transition`, `break`, `review`, `session_summary`, and `interrupted_error`. These map from the canonical lesson event; the ESP32 client never infers a lesson state by scraping the child page.

Lifecycle is `idle`, `queued`, `speaking`, `paused`, `completed`, `interrupted`, or `error`. Order for an ordinary spoken event is `queued` → `speaking` → optional `paused`/`speaking` → `completed`. `interrupted` and `error` are terminal for input gating. A new presentation revision supersedes the previous revision. Lifecycle-only updates may retain the same revision.

The presentation coordinator remains the audio authority. A device `frame_ack` acknowledges display delivery only. It cannot start or complete speech, claim presentation ownership, or release microphone/answer gating. Browser speech owns those callbacks by default. With `REACHY_BUDDY_SPEECH_OUTPUT=fake`, only the fake Reachy speaker controls the speech lifecycle; with `REACHY_BUDDY_SPEECH_OUTPUT=reachy`, only the physical Reachy speaker does, and both the browser and the ESP32 mirror the same revision as visual surfaces.

## Connection, full resync, acknowledgement and heartbeat

The first client message must be:

```json
{"protocol_version":1,"type":"hello","client_id":"esp32-laptop-1","mode":"touch"}
```

`mode` is `touch` or `display_only`. After every initial connection and reconnection, the server sends exactly the latest complete frame. The client discards any buffered frame whose revision is below the current displayed revision. Actions are never replayed during resync.

After rendering a frame, the client sends:

```json
{"protocol_version":1,"type":"frame_ack","revision":18}
```

The server responds with `frame_ack_result` containing `accepted`, `duplicate`, and `stale`. Duplicate and stale acknowledgements do not touch lesson or speech state. A missing acknowledgement causes the same complete frame to be retried after the configured ACK timeout, up to the configured retry limit. Retry counters and the last bounded error are diagnostic state only.

The server periodically sends a `heartbeat` with the current revision. The client answers with the same message shape. No heartbeat within the configured stale interval marks the connection `stale/timed-out`; a later heartbeat moves it through `recovering` to `connected`. Reconnect delay begins at 250 ms by default, doubles, and is capped at 4 seconds. There is no tight retry loop.

The ESP32 accepts complete text WebSocket payloads only. Fragmented transport
chunks are assembled into one fixed 4097-byte buffer and rejected on length,
offset or total mismatch; parsed frames are built in temporary bounded state
before the displayed state changes. A lower presentation revision is ignored.
The display ACK is sent only after the LVGL state has been applied. Same-revision
lifecycle updates remain valid. Wi-Fi loss, WSS loss, server restart and device
restart all return through a full-state hello/resync; actions are never queued
for replay while offline.

## Touch actions and at-most-once semantics

Touch messages include both the displayed revision and a unique action ID:

```json
{
  "protocol_version": 1,
  "type": "action",
  "action_id": "touch-f7029f6d",
  "revision": 18,
  "action": "hint"
}
```

The only actions are:

- `choose_lesson`, with one enabled `lesson_type` (`math`, `phonics`, `geography`, `asl`, or `mixed`);
- `repeat`;
- `hint`;
- `skip`;
- `continue` after a segment transition, break, or review introduction;
- `confirm_asl` for manual **I made the sign** self-report; and
- `stop`.

No answer or grading action exists in v1. Typed and confirmed speech answers continue through the existing deterministic answer API. A simulated camera candidate cannot send `confirm_asl` on its own.

The server first checks its bounded `(client_id, action_id)` result cache, then revision, then whether the action is enabled in the complete frame. Repeating an ID returns `duplicate=true` without applying it again. An older revision returns `stale=true`. A display-only connection receives an error and applies nothing. The `action_result` includes the action ID, acceptance flags, current revision, and a bounded nullable error.

The physical client persists a monotonic action counter in NVS before sending
an action and formats it as a bounded token. It never derives an ID from the
hardware MAC/USB serial and never stores an offline action queue. Runtime
`display_only` mode and build-time `CONFIG_RLB_FORCE_DISPLAY_ONLY` both render
without action controls.

## Learner-facing labels

Every visual surface (child page, laptop emulator, ESP32 firmware) shows the
labels below for the same protocol concept. The canonical source is
`reachy_learning/display/labels.py`; the browser surfaces load it from
`GET /api/child/config` and `GET /api/device/config`, the firmware string
tables in `rlb_ui.c` are checked against it by `tests/test_display_labels.py`,
and every button label is at most 24 characters so it fits the firmware's
fixed 214×54 px controls. The `continue` control says **Ready** because the
spoken transition, break, and review prompts end with "Tap Ready".

| Action | Label |
|---|---|
| `choose_lesson` | Choose a lesson |
| `repeat` | Hear it again |
| `hint` | Give me a hint |
| `skip` | Skip this one |
| `continue` | Ready |
| `confirm_asl` | I made the sign |
| `stop` | Stop |

| Lesson | Label |
|---|---|
| `math` | Number games |
| `phonics` | Letter sounds |
| `geography` | Map games |
| `asl` | Hand letters |
| `mixed` | Mixed adventure |

| Frame kind | Title |
|---|---|
| `lesson_choice` | Choose a lesson |
| `question` | Your question |
| `hint_feedback` | A helpful hint |
| `asl_reference_card` | Make this sign |
| `segment_transition` | Next adventure |
| `break` | Wiggle break |
| `review` | Review time |
| `session_summary` | Great work! |
| `interrupted_error` | Let's pause |

| Lifecycle | Status line |
|---|---|
| `idle` | Waiting to start |
| `queued` | Getting ready |
| `speaking` | Reachy is speaking |
| `paused` | Paused |
| `completed` | Your turn |
| `interrupted` | Stopped |
| `error` | Needs a grown-up |

Overlays (the firmware appends a short diagnostic code such as `Code N01` to the detail; codes never carry payloads or identifiers):

| Overlay | Title — detail |
|---|---|
| `connecting` | Connecting — Looking for the lesson. |
| `reconnecting` | Reconnecting — The lesson is safe. Please wait. |
| `offline` | Offline — The lesson is safe. Please wait. |
| `timed_out` | Connection timed out — The lesson is safe. Please wait. |
| `setup` | USB setup — Ask a grown-up to finish setup. |
| `needs_attention` | Let's get help — Ask a grown-up to check Reachy. |
| `paused` | Paused — Reachy will continue soon. |
| `stopped` | Let's pause — Reachy stopped talking. |

## Errors and compatibility

Protocol failures produce a bounded message such as:

```json
{
  "protocol_version": 1,
  "type": "error",
  "code": "invalid_message",
  "detail": "Unknown device message type"
}
```

Oversized, malformed, unsupported-version, unknown-field, invalid-action, and invalid-revision messages are rejected; a WebSocket may close with policy code `1008`. Oversized transport messages may be closed as message-too-large by the stack.

Version changes are explicit. A client must send exactly one supported integer version and must ignore no unknown fields because v1 rejects them. Backward-compatible additions require a new documented optional field and coordinated validation. Breaking changes—renamed semantics, new required fields, changed lifecycle order, or changed action meaning—require a new protocol version. The server does not silently coerce or downgrade versions.

## Privacy boundary

Connections, client IDs, last-seen ages, ACK/retry counters, transport errors, fake-speaker command history, fake-microphone state, fake transcripts, and simulated ASL observations stay in process memory. They are visible only on `/emulator/esp32` and parent developer diagnostics. They are not written to progress tables and are excluded from learner dashboards and portable exports.

The board stores only network/gateway provisioning and its action counter. It
does not store frames, learner prompts, answers, attempts, scores, history, or
exports. Serial output contains bounded board/health/timing facts and generic
diagnostic codes, never SSIDs, passwords, bearer tokens, certificates, client
IDs, MAC/USB identifiers, or WebSocket payloads.
