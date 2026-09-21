# ESP32-S3 physical acceptance

This checklist is the milestone-8 evidence record for the confirmed Waveshare
`ESP32-S3-Touch-LCD-4` Rev 4.0. A check stays pending until it is observed on
the attached board. Raw serial captures, network details, credentials, and
device identifiers remain under ignored `.local/device-artifacts/`; this file
contains only sanitized results.

## Baseline gate

- [x] Official Rev 4.0 LVGL demo is upright and uses the expected color order.
- [x] Backlight is steady and reset/boot behavior is repeatable.
- [x] Buttons and sliders respond at the touched coordinates across the panel.
- [x] Serial output is stable and usable heap/PSRAM are observed.

The application and component-test images must not replace the vendor baseline
until these checks pass.

## Firmware and layout smoke test

- [x] The on-device Unity component image passes strict frame parsing,
  malformed/oversized/duplicate-field rejection, provisioning validation,
  bounded reconnect calculations, persistent action-ID formatting, UTF-8
  validation/fallback, 320-character text handling, reconnect revision-epoch
  reset, picture/CVC fallback, and outbound-size tests (11 tests, 0 failures).
- [x] The application boots directly to the fixed 480×480 LVGL UI.
- [x] All nine frame kinds and six of the seven lifecycle states were applied
  and acknowledged by the board on the wording-parity firmware (2026-09-04,
  driven over the Pi's loopback API with a dedicated acceptance learner): 120
  frames across 50 revisions, 0 rejected, 0 render failures, 0 stale, 0
  acknowledgement gaps, apply latency 4–52 ms (median 6 ms), no watchdog or
  panic lines, minimum internal heap steady at about 113 KiB. The `error`
  lifecycle did not occur because the speaker never failed; the visual
  "no overflow / no missing glyphs / controls stay put" judgement was not
  observed by the owner during this run and remains a pending eyes-on check.
- [x] Number, object, choice, equation, letter, letter-sound, picture-word,
  CVC-word, `asl_hand`, all four progress labels, and all 26 A–Z ASL cards
  were applied and acknowledged without a render failure (same run); the
  rendering quality itself still needs the owner's eyes.
- [x] Every control is 214×54 px (Montserrat 20, two per row) in the parity
  firmware, and each acknowledged frame carried only the actions enabled for
  it (repeat, hint, skip, continue, confirm_asl, stop, and lesson choice were
  all exercised). Touch presses were not part of this run.
- [x] Pictures build (2026-09-05): flashed from the Pi's USB port with
  esptool 4.12.0 (2,324,976 bytes at 0x10000, hash verified, NVS identity
  retained; the board reconnected and acknowledged revision 0, then every
  revision of a live math and phonics session up to revision 19 with no
  retries or errors). The owner confirmed on screen that the giant number,
  the star/apple grids, the two number cards, the big equation glyphs, the
  letter cards with the example picture, and the picture beside the word or
  blanks render without overflow, missing glyphs, or misplaced controls.
- [x] Bigger-banks build (2026-09-05): flashed from the Pi's USB port with
  esptool 4.12.0 (4,269,600 bytes at 0x10000, hash verified, NVS identity
  retained; the board reconnected as the same client and acknowledged revision
  0 with no retries or errors). The picture set went from 8 emoji to 43, and
  the new layouts are three-row counting for eleven to fifteen, three number
  cards for "which is the smallest", and the `sequence` pattern row. The owner
  confirmed on screen that all three render legibly, with nothing clipped,
  overflowing, or pushing the controls off the panel.
- [x] Geography build (2026-09-05/06): first flashed from the Pi's USB port
  with esptool 4.12.0 and finally from the laptop (3,824,736 bytes at
  0x10000, hash verified, NVS identity retained). The image is smaller than
  the bigger-banks build because the never-zoomed 120 px curriculum pictures
  became 8-bit palette images. Owner-confirmed on screen on 2026-09-06 with
  the board powered from the laptop: the three-card `picture_choice` (CN
  Tower photo with Mexico, Canada, Italy), the two-card `picture_choice`
  (world map with Canada highlighted, Europe / North America), the
  `place_picture` layout (Utah outline beside "Utah"), the palette 120 px
  picture in the picture-word layout (hat), and the five lesson buttons
  (three per row at 144x54 px, 16 px font, nothing clipped). One spoken
  answer ("Tokyo" for the capital of Japan) was echoed and scored by the
  rules at 0.95 through the voice loop. Board acknowledged every revision
  with no retries once powered from the laptop.
- [ ] Display power: on the Pi's USB the board resets every two seconds at
  Wi-Fi radio start (reset reason 1, power-on/EN), on both the geography and
  the bigger-banks image, after a power cycle, and after a fresh USB
  provisioning; in USB setup mode (radio off) it sits stable. The Pi 5
  detects a 3 A supply with `usb_max_current_enable=0`, so all its USB ports
  share a 600 mA budget with the Reachy audio board and the camera (the audio
  board's DSP halted and refused a software reset in the same period, and the
  camera dropped off). Powered from the laptop the board runs normally.
  Owner follow-up: a 5 A Pi supply, `usb_max_current_enable=1` with a supply
  that can deliver it (Pi reboot), or a powered hub for the display and the
  robot.
- [ ] Display lock wedge (seen once, 2026-09-06, laptop power): after one
  refresh at boot, every frame render timed out on the display lock while
  heartbeats kept flowing (`display_refreshes=1` in the health line); a reset
  cleared it and it did not recur across seven later boots. The firmware now
  restarts itself after three consecutive display-lock timeouts.
- [ ] Runtime and build-time display-only modes show no action controls.
  Pending: both need either re-provisioning the board in `display_only` mode
  or a separate build, which would leave the board without touch until
  reverted; deferred by the owner on 2026-09-04.

## End-to-end lesson and ownership

- [x] A short math → phonics → ASL → review session completes on the real
  display, including lesson choice, repeat, hint, skip, continue, manual ASL
  confirmation, and stop (observed on the Pi deployment with the physical
  Reachy speaker, microphone and gestures).
- [x] Math and phonics answers continue through the Reachy microphone → Hailo
  Whisper `base` → transcript-confirmation path or typed entry; the ESP32
  offers no answer entry and cannot score (observed).
- [x] ASL remains learner self-report, with no camera grading (the dashboard
  recorded one `manual`/`self_reported` practice, separate from attempts).
- [x] Display ACKs do not claim speech ownership or release answer/microphone
  gating (the physical speaker owned every lifecycle; microphone requests
  were refused while speaking), and the parent dashboard records the expected
  separate activity.

## Failure and recovery matrix

| Scenario | Required observation | Result |
| --- | --- | --- |
| Dropped display ACK | Bounded retry, diagnostic after limit, later ACK recovers | Pending |
| Delayed response | No duplicate action or premature state change | Pending |
| Stale frame/action | Rejected visibly; current revision remains displayed | Pending |
| Duplicate action ID | Returned as duplicate and applied only once | Pending |
| Server restart | Recovering → full-state ACK → connected | Pass: the learning app was restarted on the Pi while the board held revision 22; it showed the offline overlay, then accepted and acknowledged the new epoch's revision 0 within seconds, and no action was replayed |
| Wi-Fi interruption | Offline overlay, bounded reconnect, no action replay | Pass (network path): with the gateway unreachable the board showed the offline overlay and retried on the bounded schedule until the router rule allowed the path; no action was replayed |
| Device reset/power cycle | NVS identity survives and latest full state returns | Pass: the board's USB was unplugged and re-plugged on the Pi; it rebooted, reconnected with its saved identity, and returned to the current screen without replaying an action |
| Wrong bearer credential | WSS upgrade fails closed with child-safe code | Pass (gateway side): missing and wrong bearer tokens were rejected at the upgrade (HTTP 403 / close 1008) from another LAN host; the board-side code display was observed earlier only for the CA case |
| Wrong CA/server certificate | TLS fails closed with child-safe code | Pass: with the earlier laptop CA still provisioned, the board showed its "Server not trusted" child-safe message against the Pi gateway and never connected |
| Provisioning reset | Only device configuration/counter are erased | Pending |
| Factory restore | Full 16 MiB backup verifies and factory UI returns | Pass: full-image write/read-back verification passed and the factory UI returned upright |
| Custom reflash | Application returns after the documented flash flow | Pass: post-factory application booted to stable USB setup mode |

The LAN listener must continue to return only its minimal health response and
authenticated device WebSocket; `/`, child, parent, API, export, static,
diagnostic, documentation, and query-credential requests must fail. The main
application remains bound to loopback.

## Measurements

Record observed values and set pass/fail limits from those measurements before
claiming readiness:

| Measurement | Observed | Pass/fail limit | Result |
| --- | ---: | ---: | --- |
| Reset to application-ready time | 896 ms | At most 2,000 ms | Pass |
| First secure connection time | 19–35 s on the guest network | At most 45 s after reset | Pass in the earlier reachable topology; repeat pending |
| Reconnect sequence (250/500/1000/2000/4000 ms cap) | Exact sequence passes on-device; ordinary restart reconnected in under 10 s | Exact bounded sequence and full-state recovery | Partial; high→low end-to-end repeat pending |
| Frame parse/render-to-ACK latency | 4–12 ms | At most 50 ms | Pass |
| Minimum free internal heap | At least 113 KiB in connected runs; 152,880 bytes in the corrected-metric offline run | At least 96 KiB | Pass |
| Free PSRAM | Approximately 6.16 MB | At least 5.5 MB | Pass |
| Elapsed LVGL refresh cadence | 0.23–0.30 Hz while the reconnect overlay changed | Measure during an active representative lesson | Pending; offline sample only |
| Application binary / 8 MiB partition | 3,824,736 bytes / 8,388,608 bytes (geography build, flashed with esptool 4.12.0 on 2026-09-06 from the laptop; NVS identity retained). The bigger-banks build before it was 4,269,600 bytes (51%, over the half cap), the pictures build 2,324,976 bytes and the wording-parity build 1,782,528 bytes | Fits with at least 50% free | Pass (54% free) |

The build-only size row is not physical acceptance. Runtime values above came
from the attached board. The refresh field is computed from refresh-count delta
over elapsed wall time (`refresh_hz_x100`); cumulative render work remains a
separate `render_ms` field and is not reported as frames per second.

## Recorded physical evidence

- The original factory demo and the official Rev 4.0 LVGL demo were each
  observed upright with normal color and touch response before custom flashing.
- A full 16 MiB factory backup was read twice and verified byte-for-byte by
  SHA-256. The backup and raw logs remain in ignored local artifacts.
- The custom application was provisioned over USB without placing secrets in
  arguments or logs, completed authenticated WSS/ACK exchange, and advanced a
  real math prompt from an allowlisted touch action.
- The component-test image passed 9/9 twice before the reconnect/picture fixes,
  then 11/11 after those regression tests were added. The custom application
  was reflashed afterward and retained its NVS identity.
- The complete factory image was subsequently restored to all 16 MiB and the
  restore tool verified the full device contents against the backup. The
  restored factory UI was then confirmed on the physical display before the
  final custom reflash.
- The final custom reflash exposed and then fixed a busy USB-setup polling loop
  that starved the idle task. The corrected unconfigured application remained
  in USB setup mode without another watchdog warning.
- After the workstation restart, the guest network assigned the laptop and
  board to different client subnets. The board correctly shows its offline
  overlay and retries with the bounded policy, but remaining LAN acceptance is
  paused until both devices have direct local reachability.
- Raspberry Pi move (integrated bring-up): the board was re-provisioned over
  the Pi's USB port with the Pi-generated CA, gateway address, and credential,
  without reflashing. Two tool defects were fixed on the way: the provisioning
  tool's DTR/RTS handling held an ESP32-S3 in reset for as long as the port was
  open (RTS must be cleared before DTR), and RESET re-enumerates the USB
  serial device, so the tool now waits, reconnecting as needed, for the
  firmware's own "USB setup mode" console line before sending anything.
- Firmware observation to fix in the next firmware revision: after a
  successful provision the application stays in the setup loop and the LVGL
  task starves the idle task until the task watchdog fires; a reset is
  required to boot with the new configuration. The unconfigured path was
  already corrected earlier; the post-provision path was not.
- The software-only setup-mode entry idea does not work: the USB-Serial-JTAG
  boot-strap line only acts during the reset sequence, so the deliberate
  BOOT-button check after application start must be satisfied by hand
  (press RESET, then hold BOOT within half a second for about three seconds).
- With the new configuration the board associated with the 2.4 GHz network
  and began TLS connection attempts to the gateway; they timed out because the
  IoT network is a separate subnet whose clients may not initiate connections
  to the Pi's LAN address. The remaining rows wait for a router rule allowing
  only that network to reach the Pi's address on TCP 8443.
