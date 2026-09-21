# Raspberry Pi deployment

The service is intentionally loopback-only (`127.0.0.1:8042`). Use ordinary
OpenSSH through the tailnet; do not enable Tailscale SSH, Funnel, public
ingress, routes, or an exit node.

Remote testing uses Tailscale Serve (owner decision, 2026-09-04): it proxies
`https://<pi>.<tailnet>.ts.net/` to the loopback listener for tailnet devices
only, with a tailnet-issued certificate, so browser microphone capture works
in a secure context. It is enabled with `sudo tailscale serve --bg 8042` and
removed with `sudo tailscale serve --https=443 off`; `tailscale funnel status`
must keep reporting tailnet-only. The application still binds loopback, does not trust
forwarded client addresses (uvicorn `proxy_headers=False`), and only accepts a
WebSocket whose page origin matches the served host; the physical device
gateway on 8443 is not served.

## Layout

- `/opt/reachy-learning-buddy`: exact read-only source snapshot, owned by the selected deployment account.
- `<user-home>/.local/share/reachy-learning-buddy`: `0700` mutable data, backups, model cache, and uv cache.
- `/etc/reachy-learning-buddy/environment`: `0600`, `root:root`, configuration only.

Choose an existing unprivileged account whose home is `/home/<linux-user>`. Set
`DEPLOY_USER` and resolve `DEPLOY_HOME` before using the commands below.

```bash
export DEPLOY_USER=reachy
export DEPLOY_HOME=$(getent passwd "$DEPLOY_USER" | awk -F: 'NR == 1 { print $6 }')
test -n "$DEPLOY_HOME" && test "$DEPLOY_HOME" = "/home/$DEPLOY_USER"
install -d -m 0700 "$DEPLOY_HOME/.local/share/reachy-learning-buddy"/{data,backups,hailo-cache,uv-cache}
sudo install -d -m 0750 /etc/reachy-learning-buddy
sudo install -m 0600 -o root -g root deploy/pi/.env.example /etc/reachy-learning-buddy/environment
```

## Exact deployment

`deploy/pi/deploy_snapshot.sh <user@host> [ref]` performs the whole sequence
below from the laptop: it refuses a dirty tracked tree, archives the exact
commit, backs up the learner database through SQLite's online backup API,
keeps the previous checkout at `/opt/reachy-learning-buddy.prev` for
rollback, reuses the existing virtual environment, syncs the frozen lockfile
with the `reachy-hardware` and `reachy-voice` extras (override with `REACHY_DEPLOY_EXTRAS`; dropping `reachy-voice` uninstalls Piper from the reused venv),
installs a changed unit file, restarts the service, and fails unless
`/health` reports the deployed commit. The manual steps remain documented
for auditing and recovery.

Commit and review the source first. Archive it from the laptop over existing
strict-key SSH; this sends neither Git credentials, laptop keys, `data/main.kcl`,
learner data, audio, browser data, nor models.

```bash
git archive --format=tar HEAD | ssh "$DEPLOY_USER@TAILNET_HOST" 'rm -rf /tmp/reachy-learning-buddy.new && mkdir /tmp/reachy-learning-buddy.new && tar -x -C /tmp/reachy-learning-buddy.new'
```

On the Pi: verify the handed-off commit, then replace the explicit checkout,
sync dependencies, and enable the service:

```bash
sudo chown -R "$DEPLOY_USER:$DEPLOY_USER" /tmp/reachy-learning-buddy.new
sudo rm -rf /opt/reachy-learning-buddy
sudo mv /tmp/reachy-learning-buddy.new /opt/reachy-learning-buddy
sudo -u "$DEPLOY_USER" "$DEPLOY_HOME/.local/bin/uv" sync --group dev --frozen
sudo install -m 0644 deploy/pi/reachy-learning-buddy@.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now "reachy-learning-buddy@$DEPLOY_USER.service"
```

The snapshot carries `src/reachy_learning/DEPLOYED_REVISION`, which
`git archive` fills with the exact source commit through `export-subst`; the
running service reports it as `source_commit` on `GET /health` and
`deploy/pi/healthcheck.sh` prints it, so the deployed revision is auditable
without any repository credential on the Pi.

`uv sync --frozen` requires the committed `uv.lock`. The application runs as
the selected account, has no capabilities, bounded restart attempts, journald logs, and a
restrictive umask.

## Physical Reachy Mini Lite

The application virtual environment installs the pinned official SDK through
the `reachy-hardware` extra (reachy-mini 1.10.0 without MuJoCo). The daemon is
a separate loopback-only user unit, `deploy/pi/reachy-mini-daemon.service`,
run in the selected account's lingering session so it survives logout and starts at
boot. It is started with `--no-media`, so the learning-buddy service is the
only owner of Reachy's speaker and microphone through the session's PipeWire
server (`XDG_RUNTIME_DIR=/run/user/1000` in the service unit), and with
`--dataset-update-interval 0 --no-preload-datasets` so no background network
checks run. Serial access uses the existing `dialout` membership; device nodes
stay group-only and are located by USB identity, never by `/dev/ttyACM*`
number. Audio devices are selected by the PipeWire description
`Reachy Mini Audio`; the camera's own capture device is never selected.

```bash
install -d -m 0700 ~/.config/systemd/user
install -m 0644 /opt/reachy-learning-buddy/deploy/pi/reachy-mini-daemon.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now reachy-mini-daemon.service
curl -s http://127.0.0.1:8000/api/daemon/status
```

The Piper voice lives outside the checkout in the private
`~/.local/share/reachy-learning-buddy/tts/` directory and is referenced by
`REACHY_BUDDY_TTS_VOICE`; the application never downloads a model at runtime.
The approved engine is `piper-tts` 1.7.0 (PyPI, GPL-3.0-or-later, `reachy-voice`
extra) and the approved voice is `en_US-libritts_r-medium` from the
`rhasspy/piper-voices` Hugging Face repository (dataset LibriTTS-R, CC BY 4.0,
22.05 kHz, 904 speakers; one speaker index is pinned by
`REACHY_BUDDY_TTS_SPEAKER_ID`). Verify the files before copying them:

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `en_US-libritts_r-medium.onnx` | 78,580,914 | `10bb85e071d616fcf4071f369f1799d0491492ab3c5d552ec19fb548fac13195` |
| `en_US-libritts_r-medium.onnx.json` | 20,123 | `b471dc60d2d8335e819c393d196d6fbf792817f40051257b269878505bc9afb3` |

### Presence assets: recorded moves and the face model

The move catalog and the YuNet face model are built on the laptop
(`scripts/build_move_catalog.py`, pinned dataset and model revisions, hashes in
`docs/robot-moves-provenance.json`) and shipped with
`deploy/pi/sync_presence_assets.sh <linux-user>@<pi>` into the private data
directory: `~/.local/share/reachy-learning-buddy/moves/` (index, trajectories,
decoded sounds) and `~/.local/share/reachy-learning-buddy/models/face_detection_yunet_2026may.onnx`
(SHA-256 `ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0`).
The Pi downloads nothing; the loader rejects a catalog whose hashes or
measurements do not match. Environment (added 2026-09-05):

```
REACHY_BUDDY_MOVES=on
REACHY_BUDDY_MOVES_ROOT=<USER_HOME>/.local/share/reachy-learning-buddy/moves
REACHY_BUDDY_IDLE_LIFE=on
REACHY_BUDDY_FACE_TRACKING=on
REACHY_BUDDY_FACE_MODEL=<USER_HOME>/.local/share/reachy-learning-buddy/models/face_detection_yunet_2026may.onnx
REACHY_BUDDY_DAEMON_WATCHDOG=on
```

The daemon watchdog (added 2026-09-06 after the daemon sat in "Motor
communication error" from 13:01 to the next morning) runs
`systemctl --user restart reachy-mini-daemon.service` from inside the service
when the daemon reports an error, at most once per 5 minutes; the unit file
is unchanged. `presence.daemon` in `/api/device/diagnostics` shows the
daemon state, the last error text, and every watchdog restart.

Face tracking reads the Reachy Mini Camera by USB identity
(`/dev/v4l/by-id/*Reachy_Mini_Camera*-video-index0`) in its raw YUYV 5 fps
mode, so the daemon keeps running `--no-media` and the learning-buddy service
stays the only owner of the speaker and microphone. Measured on 2026-09-05:
about 6 % of one core for camera plus detection, 11 ms per frame. The
`presence` block of `/api/device/diagnostics` shows the head owner, moves,
idle life, and tracking (face count and bearing only).

### Audio board keep-alive

Install `deploy/pi/wireplumber/60-reachy-audio-keepalive.conf` into
`~/.config/wireplumber/wireplumber.conf.d/` and restart WirePlumber
(`systemctl --user restart wireplumber`). It disables idle suspend for the
Reachy card only, so its ALSA streams stay running between lesson events the
way the official daemon's permanent pipelines keep them; both observed DSP
halts happened while the card had been suspended.

### Audio board recovery

The XMOS XVF3800 audio board can halt its DSP while still enumerating on USB:
playback opens but capture is digital silence, the kernel logs USB-audio clock
validity errors on every stream start, and every AEC/audio-manager control
read fails while the device-information block still answers. A USB port reset
or a robot wall-power cycle does not help because the board is bus-powered
from the Pi. The firmware's own soft-reboot command does; run the deliberate,
confirmation-gated tool (it refuses to act on a healthy board and changes no
firmware, DSP, or AEC parameter):

```bash
cd /opt/reachy-learning-buddy && .venv/bin/python scripts/reset_reachy_audio.py
```

The learning-buddy service does not need a restart afterwards; PipeWire
re-detects the card and the application selects it again by description.

The same soft reboot is available from the parent console over the tailnet:
the developer panel shows the board's DSP health and silent-capture streak
(`audio_board` in `/api/device/diagnostics`) and its **Reset Reachy audio**
button asks for confirmation, then calls `POST /api/parent/audio/reset`. The
service performs the reboot in a worker thread and reports the outcome; the
lesson's auto-listen stays off while the DSP does not respond and resumes
once it answers again. With `REACHY_BUDDY_AUDIO_BOARD_WATCHDOG=on` (set on
the Pi on 2026-09-05 at the owner's request, after the board halted twice in
one day, once right after a service restart) the service also probes the DSP
every minute while audio is idle and performs the same soft reboot by itself,
at most once per 10 minutes; `audio_board.watchdog` in the diagnostics shows
its checks and outcomes.

## Physical ESP32 gateway on the Pi

Secrets live in `~/.local/share/reachy-learning-buddy/device-secrets` (mode
0700, files 0600) and are referenced from the root-owned environment file;
`REACHY_BUDDY_DEVICE_SECRETS_DIR` points the tools there. Generate the identity
once with `scripts/setup_device_gateway.py` (host = the Pi's current LAN
address) and re-provision the board over the Pi's USB port with
`scripts/provision_esp32.py --wait-setup --wifi-file <secrets>/wifi.env`. The
gateway listener binds only that LAN address on 8443; the learner app stays on
loopback. If the display joins a separate IoT network, the router must allow
that network to reach only the Pi's address on TCP 8443. Rotate by re-running
the setup tool into an empty secrets directory, restarting the service, and
re-provisioning; revoke by removing the client entry from `devices.json`.

## Hailo-8L Whisper base

The validated combination is HailoRT **4.23.0** with Hailo Apps **26.03.1** at
commit `891ce701c2ebe239a5d277759eb75a30f76678a9`, which supports Hailo-8L.
Keep Hailo Apps separate from the application environment and install only its
speech-recognition extra (with the Pi's system Hailo Python bindings visible):

```bash
git clone --detach --branch 26.03.1 https://github.com/hailo-ai/hailo-apps.git "$DEPLOY_HOME/.local/share/reachy-learning-buddy/hailo-apps"
cd "$DEPLOY_HOME/.local/share/reachy-learning-buddy/hailo-apps"
git checkout 891ce701c2ebe239a5d277759eb75a30f76678a9
"$DEPLOY_HOME/.local/bin/uv" venv --clear --python /usr/bin/python3 --system-site-packages .venv
.venv/bin/pip install -e '.[speech-rec]'
```

Point `/usr/local/hailo/resources` at the private `hailo-cache` directory and
keep only these checked assets: the Hailo-8L `base` encoder and decoder HEFs,
`token_embedding_weight_base.npy`, and `onnx_add_input_base.npy`. The first
official base inference was successful with a synthetic audio file, producing
the expected non-speech caption. Record `sha256sum` output at provisioning and
do not fetch `tiny` or `tiny.en` assets.

Hailo Apps 26.03.1 has an upstream resolver quirk: its automatic NPY download
groups all Whisper variants by application tag. Once the two base NPY assets
are present, the official CLI does not invoke that path. If they are missing,
obtain only those two named base assets from the pinned Hailo Apps resource
manifest, verify their checksums, and then run:

```bash
"$DEPLOY_HOME/.local/share/reachy-learning-buddy/hailo-apps/.venv/bin/python" -m hailo_apps.python.standalone_apps.speech_recognition.speech_recognition \
  --audio /path/to/audio.wav --arch hailo8l --variant base
```

The validated base-only resource manifest was:

| File | SHA-256 |
| --- | --- |
| `base-whisper-encoder-5s_h8l.hef` | `f58929ef9ba61cd443d2707c6a0effe65ad7eb035b56a85ae611c0084c6aac6b` |
| `base-whisper-decoder-fixed-sequence-matmul-split_h8l.hef` | `117c7627afaa1ec653c3c670ca893c0153a79010d3a7add64c412b3e5f312f57` |
| `token_embedding_weight_base.npy` | `9e83abd1faf2b66a8931dd58ff7b8207d301395f5486d6c069d6cd415e1ba3e6` |
| `onnx_add_input_base.npy` | `e39b7d22435d08891c3c77b3e2cb32474917c3a1215ad83200a0b8019bb9452d` |

At validation time this cache occupied 297 MiB. Hailo Apps is MIT-licensed;
the model artifacts came from its pinned official resource manifest and remain
outside Git. Review the artifact provider's terms before redistributing them.

## Validation evidence

- Official Hailo audio-file inference completed successfully with Hailo-8L and
  Whisper `base`; a one-second synthetic tone completed in 0.8 seconds of
  reported inference time and returned a non-speech caption as expected.
- The application service restarted cleanly, reported `hailo_whisper` ready,
  remained loopback-only, and converted that caption into the expected
  no-speech response at the upload endpoint. The first end-to-end request took
  6.671 seconds, including audio conversion and process startup.
- `/child` and STT status were reached only through a temporary SSH tunnel;
  the tunnel was then closed.
- An approved browser push-to-talk turn captured audio on the laptop, was
  transcribed on the Pi by Hailo-8L, populated the child confirmation field,
  and advanced deterministic scoring only after the explicit Answer action.
  No test audio or transcript was retained.
- A stopped-service database backup was restored byte-for-byte by SHA-256 and
  the service returned to the healthy Hailo-ready state.
- One approved reboot returned Tailscale, HailoRT, the application service,
  and Hailo STT to their healthy states.

Browser microphone capture and the physical Reachy hardware are intentionally
left for the final connected-hardware session.

## Tunnel, backup, and recovery

```bash
ssh -N -L 8042:127.0.0.1:8042 "$DEPLOY_USER@TAILNET_HOST"
sudo systemctl stop "reachy-learning-buddy@$DEPLOY_USER.service"
install -m 0600 "$DEPLOY_HOME/.local/share/reachy-learning-buddy/data/reachy_learning.db" "$DEPLOY_HOME/.local/share/reachy-learning-buddy/backups/reachy_learning.db.TIMESTAMP"
sudo systemctl start "reachy-learning-buddy@$DEPLOY_USER.service"
```

Use the tunnel for `/child` and `/console`. To restore, stop the service, copy
one selected `0600` backup to the database path as the selected deployment account, then
start it. Roll back code by stopping the service, restoring the prior snapshot,
and starting it. Run `deploy/pi/healthcheck.sh` and inspect
`journalctl -u "reachy-learning-buddy@$DEPLOY_USER.service"` for non-sensitive diagnostics.

Keep the working HailoRT stack intact. The separate Hailo Apps environment is
only for the official Hailo-8L Whisper `base` audio-file CLI and is selected by
`REACHY_BUDDY_HAILO_PYTHON`.

## Troubleshooting

```bash
systemctl --user status reachy-mini-daemon.service
curl -s http://127.0.0.1:8000/api/daemon/status
.venv/bin/python scripts/reset_reachy_audio.py
sudo journalctl -u "reachy-learning-buddy@$DEPLOY_USER.service" -n 100 --no-pager
sudo -u "$DEPLOY_USER" deploy/pi/healthcheck.sh "$DEPLOY_USER"
sudo systemctl restart "reachy-learning-buddy@$DEPLOY_USER.service"
ss -ltnp | grep 8042
```

Expected listener: `127.0.0.1:8042` only. For rollback, stop the service,
restore the prior code snapshot, restore a selected database backup if needed,
and start the service. Tailscale and SSH are independent of this service.
