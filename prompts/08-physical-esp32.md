# Agent prompt: physical Waveshare ESP32-S3 integration

Work in the private `reachy-learning-buddy` repository. Implement milestone 8, **Physical ESP32-S3 display integration**, as a complete but carefully gated vertical slice for the Waveshare `ESP32-S3-Touch-LCD-4`, SKU `28154`.

The physical board is attached to this Arch/Omarchy laptop. At prompt-authoring time udev identified `/dev/ttyACM0` as an Espressif USB JTAG/serial debug unit and exposed a stable `/dev/serial/by-id/` symlink. Treat the current device path and serial as runtime discovery only; do not hardcode a USB path, MAC address, chip ID, or device serial in source, firmware, tests, learner data, logs, or exports. The user is not currently in the `uucp` group, and `idf.py`, `esptool`, `arduino-cli`, PlatformIO, and Ninja were not found. `cmake` and Git are present.

Before editing, read `AGENTS.md`, `TODO.md`, `README.md`, `docs/hardware-targets.md`, `docs/device-protocol.md`, `prompts/07-hardware-emulation.md`, the display protocol/mapper/emulator, WebSocket transport, presentation ownership code, configuration, ASL assets/provenance, and relevant tests. Preserve all user changes and keep `data/main.kcl` untouched. Check for live demo processes on ports 8000 and 8042; do not terminate unrelated or user-visible processes without asking.

Use only authoritative primary sources for hardware and framework decisions:

- Waveshare board wiki: <https://www.waveshare.com/wiki/ESP32-S3-Touch-LCD-4>
- Waveshare product page: <https://www.waveshare.com/product/esp32-s3-touch-lcd-4.htm>
- Espressif ESP-IDF documentation: <https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/>
- LVGL documentation: <https://docs.lvgl.io/>

The Waveshare wiki has separate resources for original, V2/V3, and V4 boards. It currently describes ESP-IDF 5.3 examples, an ST7701 RGB display path, GT911 touch, TCA9554 expansion, and LVGL 8.x, but those facts are not permission to assume this attached board's revision or pin map. Select the exact vendor demo and configuration only after identifying the physical revision.

## Dependency and permission gate

Do safe read-only discovery first. Before installing anything, changing group membership or udev rules, downloading a toolchain/vendor bundle, or writing/erasing flash, give the user one concise prerequisite report containing:

- exact missing packages/tools and why each is needed;
- the recommended framework/version based on the attached board revision and its official example;
- exact proposed installation commands for Arch/Omarchy and any project-local alternative;
- the serial-access issue and the least-privilege remedy (on Arch this will likely involve `uucp` plus a new login, but verify rather than assume);
- expected download/disk size and whether any installer executes remote code;
- the exact USB device and stable symlink that will be targeted;
- the backup and recovery plan for the current factory firmware.

Then pause for the user's approval. Never run `sudo`, change groups/udev rules, install packages, source an unreviewed remote script, erase flash, or flash firmware silently. Prefer a pinned project-local ESP-IDF environment where practical. Do not use Arduino or PlatformIO merely because it is convenient; prefer the official revision-matched ESP-IDF example unless discovery proves another supported route is safer.

## Outcome

The attached 480×480 board boots directly into a polished LVGL child display, provisions locally without secrets in Git, connects over the local network to a dedicated authenticated device endpoint, mirrors protocol-v1 lesson state, sends allowlisted touch actions with at-most-once semantics, survives server/Wi-Fi/device restarts, and can be recovered to the backed-up factory image. The child browser, parent portal, emulator, MockRobot, MuJoCo, browser voice/microphone, curriculum, scoring, and exports remain working.

## Required scope

### 1. Identify, back up, and baseline the exact board

1. Resolve the stable `/dev/serial/by-id/` target and confirm it maps to the one attached Espressif device. Refuse ambiguous multi-device targeting.
2. Record non-destructive chip information with the approved Espressif tooling: chip family/revision, flash size/mode, PSRAM detection, boot mode, and relevant eFuse summary. Do not read or expose keys, credentials, or unique identifiers beyond what is required for local targeting.
3. Obtain the PCB revision from visible silkscreen or a clear user-supplied photo. USB identity and chip revision do not establish PCB revision. If the marking is not visible, ask the user; do not guess.
4. Capture bounded factory serial output and test the existing screen/touch behavior before writing flash. Redact identifiers and network data from committed documentation.
5. Before the first write, make a complete restorable factory-flash backup in a gitignored local artifact directory, record its SHA-256 and flash geometry, and prove the restore command can target only the resolved device. Do not commit the binary or device identifiers.
6. Use the exact official Waveshare schematic/demo package for the confirmed revision. Store source URLs, versions, and checksums. Do not copy an entire opaque vendor archive into the repository.
7. Run the revision-matched vendor display/touch baseline before application firmware. Confirm display color/order, backlight, touch coordinates, rotation, reset/boot behavior, usable heap/PSRAM, and stable serial logging.

### 2. Add maintainable firmware

8. Create a focused `firmware/esp32/` ESP-IDF project with pinned, documented component versions and reproducible build/flash/monitor commands. Keep board-specific pins, buses, timing, expander, display, backlight, touch, and revision differences in one typed/configured board-support layer derived from the official source.
9. Use LVGL with a fixed 480×480 logical layout. Implement accessible touch targets, bounded text, deterministic typography, offline/reconnecting overlays, progress, errors, and safe fallback rendering. Avoid a web browser, DOM mirroring, remote assets, dynamic code, or an oversized UI framework.
10. Implement every protocol-v1 frame kind: lesson choice, question, hint/feedback, ASL reference card, segment transition, break, review, session summary, and interrupted/error. Cover idle, queued, speaking, paused, completed, interrupted, and error lifecycles.
11. Render the existing bounded activity visuals: numbers, objects, choices/equations, letters/sounds, picture/CVC words, progress, and A–Z ASL reference cards. Convert approved repository assets into bounded firmware resources with a reproducible script and attribution preserved. Measure final partition and RAM/PSRAM use. Do not fetch assets at runtime.
12. Treat unsupported Unicode/emoji explicitly with local icons or deterministic fallbacks; do not silently display missing glyph boxes. Prove long valid 320-character text and every frame kind fit or scroll safely without corrupting touch controls.
13. Implement touch mode and a build/runtime display-only mode. Only expose actions present in `frame.actions`: lesson choice, repeat, hint, skip, continue, manual ASL confirmation, and stop. Do not add answer entry, scoring, camera grading, or hidden developer actions.

### 3. Implement the physical protocol-v1 client

14. Implement the documented 4096-byte maximum JSON WebSocket client with strict protocol versioning and bounded allocation. Reject malformed, oversized, unsupported, or unknown-field messages without crashing or retaining partial lesson state.
15. Generate/persist a random non-identifying client ID. Never use or expose the hardware MAC/USB serial as the protocol client ID.
16. After initial connection or reconnection, render the latest full frame and acknowledge only after the display state is applied. Display acknowledgement must never claim speech ownership or release microphone/answer gating.
17. Implement heartbeat, stale/recovering/connected diagnostics, bounded exponential reconnect, full resync, stale-frame rejection, server restart recovery, Wi-Fi loss recovery, and device reboot recovery without replaying actions.
18. Generate unique action IDs, bind every action to the displayed revision, retain enough bounded state across reconnects to avoid accidental replay, and handle accepted/duplicate/stale/error action results visibly but unobtrusively.
19. Keep serial logs bounded and redact SSIDs, passwords, tokens, certificates, device identifiers, learner prompts where practical, and all answer/history data. No learner history belongs on the ESP32.

### 4. Add safe local provisioning and a device-only server surface

20. Preserve the main FastAPI app's loopback-only default. Do **not** solve physical connectivity by binding the child app, parent portal, SQLite/export endpoints, or developer diagnostics to `0.0.0.0`.
21. Add a separate, narrowly scoped physical-device gateway/listener on an explicitly configured private-network interface and port. It exposes only the protocol-v1 WebSocket and a minimal non-sensitive health response. Reuse the existing `DeviceHub`, validation, frame mapping, idempotency, and presentation/display-ownership rules rather than forking the protocol.
22. Authenticate the physical device with a per-device secret provisioned locally and stored outside Git. Prefer `wss://` with certificate/CA pinning plus a non-query-string credential so prompts and actions are not exposed to passive LAN observers. If the chosen ESP-IDF client cannot support the proposed mechanism, stop and present a threat-modelled alternative; do not silently downgrade to an unauthenticated LAN WebSocket.
23. Add USB-serial provisioning for Wi-Fi SSID/password, gateway host/port, device credential, trust material, and touch/display-only mode. Never compile credentials into firmware, echo them, pass them on command lines, store them in shell history, or commit generated NVS/certificates. Store secrets in NVS and provide a deliberate local reset/reprovision path.
24. Fail closed when configuration, certificate validation, authentication, protocol version, or server identity is invalid. The board should show a child-safe offline message and bounded diagnostic code rather than a secret or raw exception.
25. Add strict settings validation, `.gitignore` coverage, example configuration containing placeholders only, local certificate/provisioning scripts that avoid secret arguments, and documentation for laptop-IP changes and later Raspberry Pi migration.

### 5. Verify the physical system

26. Add host tests for the device-only gateway, authentication, route isolation, protocol reuse, lifecycle ownership, stale/duplicate actions, reconnect/full resync, invalid messages, configuration, and secret/export exclusion. Preserve the full existing Python/browser suite.
27. Add firmware unit/component tests where practical for protocol parsing, revision comparison, action-ID behavior, reconnect calculations, bounded text/layout helpers, provisioning validation, and secret redaction. Include a hardware smoke-test checklist when behavior cannot be automated.
28. Physically exercise every frame kind and allowlisted action using a short math → phonics → ASL → review lesson. Confirm ASL remains manual self-report and display acknowledgements never affect speech/input gating.
29. Test power cycle, reset, server restart, Wi-Fi interruption, wrong credential/certificate, dropped acknowledgement, delayed response, stale frame/action, duplicate action, display-only mode, and factory-image restore. Record exact results without committing secrets or unique device identifiers.
30. Measure boot time, first-connect time, reconnect bounds, frame render/ack latency, minimum free internal heap, PSRAM use, firmware/partition sizes, and representative LVGL frame rate. Establish documented pass/fail limits from observed behavior rather than claiming production readiness without evidence.
31. Update `docs/hardware-targets.md`, `docs/device-protocol.md`, `README.md`, and `TODO.md` with only verified physical facts, launch/provision/flash/recovery instructions, security boundaries, measurements, and known limitations. Mark the PCB revision and milestone complete only after physical acceptance passes.

## Safety and non-goals

- Keep the device and laptop on a trusted private network. No cloud relay, port forwarding, public bind, MQTT broker, remote telemetry, OTA service, BLE provisioning, captive portal, fleet management, or internet account.
- Do not expose parent/child HTTP routes to the LAN, weaken the loopback invariant, or store learner data on the board.
- Do not change curriculum, deterministic scoring, mastery, speech ownership, Reachy audio, Hailo, Pi deployment, camera/ASL grading, or robot motion behavior.
- Do not add physical answer scoring. Spoken answers still use the existing microphone → STT → transcript confirmation → deterministic scorer path.
- Do not erase security eFuses, enable flash encryption/secure boot, burn irreversible fuses, alter USB-JTAG availability, modify partition tables destructively, or add OTA until separately approved and backed by a recovery design.
- Do not commit factory dumps, build artifacts, firmware binaries, `.env` files, NVS images, Wi-Fi credentials, device tokens, certificates/private keys, MAC/USB serials, raw serial logs, captured learner data, or downloaded vendor/toolchain archives.
- Do not install packages or modify system permissions without the dependency gate above.

## Acceptance checks

- The exact PCB revision is established from the physical board and mapped to an authoritative revision-matched schematic/demo; no pins/controllers are guessed.
- A SHA-256-recorded, gitignored factory backup exists and a device-specific restore procedure is documented before application flashing.
- Clean firmware build succeeds from documented pinned dependencies; flash and serial monitor target the stable resolved device path.
- Physical LCD/backlight/touch/rotation work across all protocol-v1 states, with no layout overflow, missing-glyph boxes, touch inversion, or accidental action duplication.
- The real board completes the shortened mixed lesson and the parent dashboard records correct math/phonics attempts plus separate manual ASL practice.
- The ESP32 survives power/Wi-Fi/server interruptions and returns through recovering to connected with the latest full state and no replayed action.
- The main application remains loopback-only; the LAN listener exposes only the authenticated device surface; invalid credentials/certificates and non-device HTTP routes fail closed.
- Wi-Fi and authentication material survive reboot in NVS, can be deliberately reset, never appear in committed files/logs/URLs, and are excluded from learner exports.
- `uv run pytest`, Python compilation, JavaScript syntax, firmware checks/tests, and diff checks pass. The emulator remains a valid contract test and default hardware-free startup remains unchanged.
- Factory firmware can be restored from the local backup and the custom firmware can be reflashed using the documented recovery sequence.

## Handoff

Commit the completed work locally but do not push. Return:

- confirmed board/PCB/chip/flash/PSRAM/display/touch/toolchain facts and authoritative sources;
- approved dependency/permission changes and installed versions;
- factory-backup hash/location and tested restore procedure, without committing the image;
- firmware architecture, component pins/versions, partition/RAM/PSRAM measurements, and asset pipeline;
- provisioning, credential storage, WSS/authentication, and LAN-isolation design;
- physical display/touch/action/reconnect test matrix with exact results;
- host and firmware automated-test results plus manual evidence;
- known limitations, Raspberry Pi migration notes, and any separately gated follow-ups;
- commit hash and files changed.

Do not claim completion if the physical board has not been revision-identified, backed up, flashed, rebooted, exercised end to end, and recovery-tested. If any prerequisite or safety gate blocks progress, stop with the exact evidence and smallest user action needed.
