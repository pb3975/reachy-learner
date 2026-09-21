# Hardware targets

## Raspberry Pi host

- Raspberry Pi 5.
- Original 13 TOPS Hailo-8L Raspberry Pi AI Kit.
- Retail bundle: **Raspberry Pi AI Kit with Extended Turbine Case, Fan and Mega Heat Sink**, SKU `RSP-AI-C4-BLK-HFE`.
- Do not assume Hailo-8, Hailo-10H, AI HAT+ 2, onboard accelerator RAM, or local generative-model support.

### Deployment boundaries

- The Pi deployment is a non-root systemd service bound only to `127.0.0.1:8042`.
- Remote access uses an ordinary OpenSSH tunnel over the enrolled tailnet; Tailscale SSH, Serve, Funnel, exit-node advertising, subnet routing, and public ingress remain disabled.
- The working HailoRT 4.23 driver/kernel/service stack is preserved. The separate Hailo Apps 26.03.1 environment is limited to the Hailo-8L Whisper `base` speech-recognition path.
- Mutable learner data, backups, and model caches live outside the code snapshot with restrictive permissions. Raw audio remains temporary and is deleted by the application transcription flow.

## Reachy Mini Lite

Observed read-only on the Pi during the integrated bring-up:

- Motor controller: USB `1a86:55d3` (`cdc_acm`), group `dialout`, resolved by
  USB identity; the official daemon 1.10.0 found the expected motors during
  its startup configuration check and reported motor control mode disabled
  with no motion when started with `--no-wake-up-on-start`.
- Audio: `Pollen Robotics Reachy Mini Audio`, USB `38fb:1001`, S16_LE, two
  channels, 16 kHz for both playback and capture. The camera (`38fb:1002`)
  exposes a separate 8 kHz capture device that must never be selected.
- PipeWire in the lingering user session owns both cards and exposes the Reachy
  card as the default sink and source; the SDK and this application reach it
  through the PulseAudio protocol, selecting by description rather than by
  card number or serial-bearing node name.
- The XMOS board (firmware 2.1.2, build `ua-io16-lin`) halted its DSP once
  during bring-up: USB descriptors answered, playback opened, capture was
  digital silence, and AEC/audio-manager control reads failed. A USB port reset
  dropped the device off the bus and a wall-power cycle changed nothing (the
  board is bus-powered); the firmware REBOOT control command restored it.
  `scripts/reset_reachy_audio.py` is the recorded recovery path. Both halts
  happened while PipeWire had the card suspended, so the deployment installs
  `deploy/pi/wireplumber/60-reachy-audio-keepalive.conf` to keep the card
  running between lesson events, mirroring the official daemon's permanent
  streams.
- The daemon binds `127.0.0.1:8000` on the Lite version and additionally
  registers an mDNS service name on the LAN; the learning application uses
  `connection_mode="localhost_only"`.

## Child display

- Waveshare board: **ESP32-S3-Touch-LCD-4**, Waveshare SKU `28154`.
- Product description supplied by the owner: **ESP32-S3 4inch Display Development Board, 480×480, 32-Bit LX7 Dual-Core Processor, Up To 240MHz Frequency, Supports WiFi & Bluetooth, With Onboard Antenna, ESP32 With Display**.
- ESP32-S3-N16R8 module: dual-core Xtensa LX7 up to 240 MHz, 16 MB flash, and 8 MB PSRAM.
- Four-inch, 480×480, 65K-color RGB display.
- I2C-controlled, five-point capacitive touch with interrupt support.
- 2.4 GHz 802.11 b/g/n Wi-Fi and Bluetooth 5 LE with onboard antenna.
- SKU `28154` is the touch variant. The non-touch `ESP32-S3-LCD-4` counterpart is SKU `30871`.
- Official board documentation: https://www.waveshare.com/wiki/ESP32-S3-Touch-LCD-4
- Official product page: https://www.waveshare.com/product/esp32-s3-touch-lcd-4.htm

### Confirmed physical board (milestone 8)

The attached board's visible PCB marking is **Rev 4.0**; this was established
from the physical silkscreen, not inferred from USB or chip identity. Read-only
Espressif tooling reports an ESP32-S3 QFN56 revision 0.2, 16 MiB quad flash at
3.3 V, 8 MiB embedded octal PSRAM, a 40 MHz crystal, and USB Serial/JTAG mode.
Secure Boot and flash encryption are disabled; no eFuses were changed.

Revision 4.0 is matched to Waveshare's current official source repository at
https://github.com/waveshareteam/ESP32-S3-Touch-LCD-4, pinned here for the
hardware spike at commit `aa604c132ef2442013ac93910c65789763329c05`.
The official V4 BSP/component version is `waveshare/esp32_s3_touch_lcd_4`
3.0.0. Its configuration identifies:

- ST7701S 480×480 RGB LCD with 16-bit RGB565 application color;
- GT911 capacitive touch at 480×480;
- CH32V003 helper/expander at I2C address `0x24` for reset, backlight and board
  power functions;
- shared I2C SDA GPIO 15 and SCL GPIO 7;
- LCD control pins VSYNC 39, HSYNC 38, DE 40, and PCLK 41; and
- LCD RGB data GPIOs 5, 45, 48, 47, 21, 14, 13, 12, 11, 10, 9, 46, 3, 8,
  18, and 17, with controller-init SPI CS 42, SCL 2, and SDA 1.

These values live only in `firmware/esp32/main/board_v4.*` and are statically
checked against the pinned official BSP. The board layer also performs the
same bounded shared-I2C recovery sequence as the official V4 LVGL example.

The pinned framework is ESP-IDF 5.5.5 commit
`b774170ff46c393eeb5e495ea37936038d3f4f4f`, with LVGL 8.4.0 and
`espressif/esp_websocket_client` 1.5.0. The local tool versions used for the
first build are esptool 4.12.0, Espressif OpenOCD
0.12.0-esp32-20260424, and Xtensa GCC 14.2.0. The project-local toolchain and
downloaded sources are ignored by Git.

The pinned vendor tree's V4 schematic SHA-256 is
`5971b234f6b23ae66b63996a01da6dc2c9fc1722721ef24621ac8808a88d64a5`.
Its published V4 factory-recovery image
`ESP32-S3-Touch-LCD-4-V4.0-FactoryOnly-251122.bin` is 2,913,440 bytes with
SHA-256 `5db7ee79f1063465d8114cea3a4675c8c87bdf303c2a3edaf6a55414c8634706`;
it is retained only in the ignored vendor checkout and is not a substitute for
the board-specific full-flash backup. `firmware/esp32/dependencies.lock` and
the component registry checksum manifests pin the exact managed sources used
by the application build.

Before the first write, all 16,777,216 flash bytes were copied to
`.local/device-artifacts/factory-backup-20260831/factory-full-16mb.bin` with
SHA-256 `c996b103043a3d13c0ce484afc45fe2af24d026257ccac7ad965e219f963e2c7`.
An esptool full-device comparison passed. The binary, raw logs and unique
identifiers remain ignored and mode-restricted. The deliberate restore tool is
`scripts/restore_factory_esp32.py`; a restore is not considered proven until
the physical restore-and-reflash acceptance step is recorded.

### Display implementation constraints

- Design and test the emulator at a fixed 480×480 logical viewport.
- Support touch interactions while retaining a display-only rendering mode for protocol and recovery tests.
- Keep the child-display protocol independent from the browser DOM and from ESP32-specific rendering code.
- Assume an LVGL-style native UI rather than assuming the board runs the full browser application.
- Keep network payloads compact and event-oriented: lesson revision, display kind, short text, small numeric/choice data, and asset identifiers.
- Bundle/cache any required display assets deliberately; do not stream large arbitrary images for every lesson event.
- Physical acceptance must still confirm touch coordinates/rotation, usable
  heap, measured reconnect behavior, display frame rate, and factory
  restore/reflash before milestone 8 is marked complete.
