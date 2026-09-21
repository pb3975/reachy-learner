# Agent prompt: Tailnet enrollment and Raspberry Pi deployment foundation

Work from the local `reachy-learning-buddy` repository and provision the available Raspberry Pi over SSH at `<linux-user>@<private-ipv4>`. Implement milestone 9, **Tailnet enrollment and Raspberry Pi deployment foundation**, as one bounded vertical slice. Use a dedicated branch/worktree if another agent is changing the repository. The physical ESP32 milestone may be active concurrently; do not edit `firmware/esp32/`, the physical device gateway, or uncommitted work owned by that agent.

The user explicitly authorizes installation of the stable Tailscale client, a pinned `uv` installation, required application/Hailo speech dependencies, and removal of verified stale application files/services on this Pi. This is not authorization to reimage the OS, wipe a home directory, delete SSH keys, remove working Hailo drivers, change irreversible hardware settings, expose services publicly, or delete ambiguous personal data.

Before changing anything, read `AGENTS.md`, `TODO.md`, `README.md`, `docs/hardware-targets.md`, the Hailo STT adapter/tests, configuration, privacy/export code, and existing deployment-related files. Preserve local user changes and keep `data/main.kcl` untouched. Run the local baseline and report pre-existing failures. Check for concurrent agent changes before every commit.

Use authoritative primary sources for time-sensitive installation decisions:

- Tailscale Linux installation: <https://tailscale.com/docs/install/linux>
- Tailscale SSH behavior: <https://tailscale.com/kb/1193/tailscale-ssh>
- Raspberry Pi AI software: <https://www.raspberrypi.com/documentation/computers/ai.html>
- Raspberry Pi AI Kit: <https://www.raspberrypi.com/documentation/accessories/ai-kit.html>
- Hailo-8/8L speech recognition: <https://github.com/hailo-ai/hailo-apps/tree/main/hailo_apps/python/standalone_apps/speech_recognition>

Pin exact package/tool/repository versions or commits in the handoff. Do not run a remote `curl | sh` pipeline without downloading and inspecting the script first; prefer the vendor's signed APT repository and packages.

## Verified starting facts

These facts were observed read-only at prompt-authoring time; re-verify them and treat unique hardware/network identifiers as private runtime data:

- SSH key authentication works to the selected deployment target; passwordless non-interactive `sudo` is enabled.
- Hostname `reachy-mini`; Raspberry Pi 5 Model B Rev 1.0; arm64; 8 GB RAM; roughly 96 GB free; no thermal throttling was reported.
- Debian 13/Trixie with a Raspberry Pi kernel; Python 3.13.5.
- The original 13 TOPS Hailo-8L is present on PCIe. `hailortcli fw-control identify` succeeds with HailoRT firmware 4.23.0, and `hailort.service` is enabled. Preserve this working stack unless a verified compatibility requirement demands a change.
- Tailscale and `uv` are absent.
- Stale application state may include a prior conversation app, virtual environment, bridge, watchdog, service, and related processes. Re-inventory exact paths, unit definitions, ports, ownership, and dependencies before cleanup; treat them as private runtime data.

Never put the Pi's LAN/tailnet IPs, Hailo serial/part number, SSH host key, MAC addresses, tailnet name, auth URL/key, Git credentials, learner data, or private configuration in Git, test fixtures, logs, or the final report.

## Outcome

The Pi joins the user's existing tailnet, remains reachable by ordinary OpenSSH over both LAN and tailnet during migration, runs the current application from a reproducible non-root deployment, uses the working Hailo-8L for Whisper `base` STT, starts safely at boot, keeps the web application loopback-only, and can be operated through an SSH tunnel. Stale application processes/files are removed without disturbing SSH, Tailscale, HailoRT, OS boot, or unrelated user data.

## Required scope

### 1. Baseline and recovery record

1. Resolve and record the Pi's SSH host-key fingerprint out of band, then use strict host-key checking for subsequent commands. Do not continue with a changed or ambiguous key.
2. Capture a concise pre-change inventory: OS/kernel/firmware, Pi model/RAM/storage, power/throttle/temperature, time synchronization, active listeners, network interfaces, firewall, system and user services, timers/cron, installed Hailo/Reachy/Python packages, PCIe link speed, Hailo identity/status, boot configuration, and exact stale application paths. Redact identifiers and secrets.
3. Confirm that the root filesystem has ample space, DNS/NTP work, APT sources are trusted, and the system is not in a failed package state. Use APT simulation before removals/upgrades.
4. Save a root-readable/local-only recovery manifest containing unit files, package lists, old application Git status/diff, relevant non-secret configuration names, and exact cleanup actions. Store it on the Pi with mode `0600`; do not copy secrets to the laptop or repository.
5. Do not run a broad full upgrade, EEPROM update, boot-config change, firmware update, or reboot merely because official documentation mentions it. The Hailo device already works. Propose such changes separately with evidence and obtain approval immediately before any reboot or bootloader/PCIe modification.

### 2. Join the tailnet safely

6. Install the latest stable Tailscale package supported for Debian Trixie/arm64 from Tailscale's official signed repository. Record the repository, signing-key fingerprint, package version, installed files, and service status. Do not install unstable/nightly builds.
7. Enable and start `tailscaled`, then run interactive `tailscale up` without printing or requesting a reusable auth key. Give the user the one-time official authentication URL and pause while they enroll the Pi into the intended tailnet. Never store the URL/token in Git or persistent logs.
8. Do not enable exit-node advertising, subnet routing, Funnel, Serve, public ingress, DNS changes, route acceptance, unattended key-expiry changes, or Tailscale SSH by default. Ordinary OpenSSH over the encrypted tailnet is sufficient. Enabling Tailscale SSH changes ownership of port 22 on the Tailscale address and requires a separate user decision and ACL review.
9. Preserve the current LAN SSH route and `sshd` configuration until tailnet access is independently proven. From the laptop, verify Tailscale reachability, `tailscale ping`, strict-host-key OpenSSH over the tailnet address/MagicDNS name, reconnect after a `tailscaled` restart, and that LAN SSH still works.
10. Report the device's tailnet name/address only to the user, not in committed files. Do not disable key expiry; instead explain the availability/security tradeoff and leave the tailnet policy unchanged.

### 3. Remove the stale application layer

11. After tailnet and LAN SSH are both verified, map every stale process to its systemd unit, user unit, timer, cron entry, shell startup hook, or manual launch source. Stop/disable exact stale units and prove they do not respawn.
12. The user authorizes removal of the verified stale conversation app, old Reachy virtualenv, A2A bridge, XMOS watchdog, their caches/configuration, and their dedicated service definitions. Before deletion, preserve only a small local mode-`0600` manifest/diff needed for recovery. Do not archive the 1.9 GB reproducible virtualenv or blindly preserve secrets.
13. Use explicit absolute targets after verifying ownership and containment. Never target a user home directory, `/home`, `/`, a glob, unresolved variable, or recursive parent directory. Prefer moving questionable small artifacts into a dated root-readable quarantine until final verification; permanently remove only clearly reproducible stale artifacts.
14. Do not remove `~/.ssh`, shell configuration, unrelated personal files, Hailo packages/service/state, Raspberry Pi boot configuration, networking, Tailscale state, system Python, or OS packages still required. Do not purge the working Hailo stack to reinstall the same version.
15. Confirm ports previously used by stale apps are closed and no stale services are failed/enabled. Report removed paths, approximate reclaimed space, and whether recovery remains possible.

### 4. Create a reproducible Pi deployment

16. Add focused deployment assets under `deploy/pi/` in the laptop repository: an inventory/health script, environment example with placeholders only, install/update instructions, service unit template, SSH-tunnel instructions, database backup/restore procedure, and troubleshooting notes. Keep scripts idempotent, shell-checked, and safe on repeat runs.
17. Install a pinned stable `uv` for the selected deployment account from an official source, verify its checksum/signature where available, and record the version. Python 3.13 already satisfies this project's declared range; do not replace system Python or create another interpreter unless an actual dependency requires it.
18. Deploy an exact committed repository snapshot to one explicit application directory owned by the selected deployment account. Do not depend on copying private GitHub credentials to the Pi. Prefer an authenticated existing clone, a read-only deploy key approved by the user, or a local Git bundle/archive transferred over SSH. Never copy laptop SSH keys/tokens or commit credentials.
19. Keep mutable state outside the code checkout: learner SQLite data and backups in a mode-`0700` data directory; environment/secrets in a mode-`0600` config file; model/resource caches in a documented bounded location. Do not transfer laptop demo data, `data/main.kcl`, browser profiles, audio, or test exports.
20. Sync the base application and development/test dependencies first. Run with `REACHY_BUDDY_ROBOT=mock`, browser speech/microphone, display disabled unless the merged physical-device work requires otherwise, and loopback host `127.0.0.1:8042`. Physical Reachy audio/motion integration is not part of this milestone.
21. Add a non-root systemd user service or equivalently constrained service running as the selected deployment account, with an explicit working directory, environment file, restart bounds, clean shutdown, journald logging, restrictive umask, and no privileged/network capabilities. Make boot startup intentional and documented. Do not run the app as root.
22. Access `/child`, `/console`, and diagnostics remotely only through a Tailscale OpenSSH port forward such as local port → Pi `127.0.0.1:8042`. Do not bind the main app to the LAN/tailnet address, use Tailscale Serve/Funnel, or expose the parent portal without authentication.
23. Add a bounded health check that reports application reachability, service state, disk space, temperature/throttling, Hailo availability, and STT readiness without leaking learner data, environment values, IPs, or device identifiers.

### 5. Validate Hailo-8L Whisper on the Pi

24. Treat the already working HailoRT 4.23 stack as the baseline. Verify the installed kernel driver, service, Python bindings, PCIe link, architecture `hailo8l`, and a minimal official inference before adding Hailo Apps. Do not confuse this Hailo-8L with Hailo-8, Hailo-10H, or AI HAT+ 2.
25. Pin an official `hailo-ai/hailo-apps` revision documented as compatible with HailoRT 4.23 and Hailo-8L. Install only the `speech-rec` extra and its required `ffmpeg`/`libportaudio2` dependencies in a separate managed environment. Do not install Hailo-10H GenAI/LLM/VLM packages or replace the kernel runtime unnecessarily.
26. Resolve/download only the Whisper `base` Hailo-8L encoder/decoder resources required by the official standalone speech-recognition application. Record source, versions, checksums, cache size, and license/provenance; do not commit model assets.
27. Run the official audio-file CLI path first and record latency/resource/temperature evidence. Use a non-sensitive bounded test WAV and delete temporary audio immediately after validation.
28. Point `REACHY_BUDDY_HAILO_PYTHON` at the separate Hailo Apps environment and `REACHY_BUDDY_STT=hailo`. Verify the adapter status and its exact `--arch hailo8l --variant base` invocation. If current upstream output has changed so the parser fails, add a bounded compatibility fix with unit tests rather than scraping arbitrary output.
29. Through the Tailscale SSH tunnel, run a real browser push-to-talk turn: laptop browser captures audio, Pi normalizes it, Hailo-8L transcribes it, the child UI shows the transcript for confirmation, and only then does deterministic scoring occur. Preserve typed fallback and speaker/microphone exclusion. Do not claim use of a Reachy microphone or speaker in this milestone.

### 6. Verification and documentation

30. Run the full test suite on both the laptop and Pi where supported, Python compilation, JavaScript syntax, shell checks, service validation, and diff checks. If headless-browser dependencies are not present on the Pi, install only a justified package set or document which browser tests ran on the laptop and why.
31. Verify service start/stop/restart, bounded failure recovery, fresh login, tailnet reconnect, SSH tunnel access, database persistence/backup/restore, Hailo STT after service restart, no thermal throttling, and no stale process resurrection. Obtain approval immediately before the one reboot used for boot validation, if required.
32. Update `README.md`, `docs/hardware-targets.md`, and `TODO.md` with verified Pi/Tailscale/Hailo facts, commands, security/privacy boundaries, deployment paths, measured STT latency, and known limitations. Do not commit addresses, tailnet/device names, credentials, serials, auth URLs, host keys, or remote inventories.

## Non-goals

- Physical Reachy speaker/microphone routing, new robot motion adapters, XMOS changes, camera/ASL grading, or MuJoCo work.
- ESP32 firmware or device-gateway changes while the physical ESP32 agent owns that scope.
- Public web access, Tailscale Funnel/Serve, reverse proxies, TLS for parent/child routes, public DNS, accounts/authentication, subnet routing, or exit-node configuration.
- OS reinstallation, broad package purges, bootloader/firmware updates without evidence, irreversible eFuse/security changes, overclocking, or hardware disassembly.
- Hailo-10H-only GenAI, LLMs, VLMs, or automatic grading. The original Hailo-8L is used for Whisper STT only.
- Copying learner data from the laptop or storing raw child audio/transcripts beyond the existing bounded temporary/confirmation flow.

## Acceptance checks

- Tailscale stable is installed from an official signed source; the user enrolled the intended node; both LAN and tailnet OpenSSH work with strict host-key verification; neither Tailscale SSH nor public/route features were enabled implicitly.
- Exact stale app services/processes no longer run or respawn, verified stale paths are removed/quarantined, reclaimed space is reported, and SSH/Tailscale/Hailo/OS state remains intact.
- The current application runs non-root from a reproducible exact snapshot, starts at boot, stays bound to `127.0.0.1:8042`, and is reachable through a tailnet SSH tunnel.
- Learner state, configuration, caches, and backups live outside the checkout with correct permissions; no secret, identifier, address, model, audio, database, or remote inventory is committed.
- HailoRT still identifies the attached architecture as HAILO8L; official Whisper `base` audio-file inference succeeds; the application adapter reports ready and completes a real push-to-talk → transcript-confirmation → deterministic-score turn.
- Default laptop behavior and all curriculum, voice, presentation, parent, emulator, persistence, export, and MuJoCo regression tests remain green.
- Health checks, journald, service restart, tailnet reconnect, data backup/restore, thermal status, and one approved boot validation have evidence-backed results.

## Handoff

Commit repository changes locally but do not push. Return:

- redacted before/after Pi inventory and exact stale paths/services removed;
- Tailscale package/source/version, enrollment and LAN/tailnet SSH verification, with addresses and auth details omitted;
- deployment paths, permissions, exact source commit, service definition, tunnel command shape, and rollback procedure;
- HailoRT/Hailo Apps versions and compatibility source, Whisper resource provenance/checksums/cache size, and measured inference results;
- real browser microphone → Hailo transcript-confirmation evidence, without retaining audio or transcript content;
- laptop/Pi automated tests and manual/service/reconnect/backup/boot checks;
- known limitations, conflicts avoided with the ESP32 agent, commit hash, and files changed.

If tailnet authentication, private-repository access, a reboot, or an unexpected ambiguous file requires user action, pause with the exact smallest action needed. Otherwise continue autonomously through verified deployment and Hailo STT validation.
