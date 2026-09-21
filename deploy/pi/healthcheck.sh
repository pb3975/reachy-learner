#!/usr/bin/env bash
# Bounded, identifier-free deployment health report. Usage:
# deploy/pi/healthcheck.sh <linux-user>
set -euo pipefail

deploy_user=${1:?usage: healthcheck.sh <linux-user>}
if ! [[ "$deploy_user" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
  echo "linux-user must be a valid Linux account name" >&2
  exit 2
fi
unit="reachy-learning-buddy@${deploy_user}.service"
unit_state=$(systemctl is-active "$unit" 2>/dev/null || true)
printf 'service=%s\n' "${unit_state:-unknown}"

if health=$(curl --fail --silent --show-error --max-time 3 http://127.0.0.1:8042/health); then
  printf 'application=reachable\n'
  printf '%s\n' "$health" | sed -n 's/.*"source_commit":"\([0-9a-f]\{40\}\|unknown\)".*/source_commit=\1/p'
  printf '%s\n' "$health" | sed -n 's/.*"robot":"\([a-z_]*\)".*/robot=\1/p'
  curl --fail --silent --show-error --max-time 5 http://127.0.0.1:8042/api/stt/status \
    | sed -n 's/.*"available":\(true\|false\).*/stt_available=\1/p' || true
else
  printf 'application=unreachable\n'
fi

df -Pm / | awk 'NR == 2 { printf "root_free_mib=%s\n", $4 }'
if command -v vcgencmd >/dev/null; then
  vcgencmd measure_temp 2>/dev/null | sed -n 's/^temp=\(.*\)$/temperature=\1/p' || true
  vcgencmd get_throttled 2>/dev/null | sed -n 's/^throttled=\(.*\)$/throttled=\1/p' || true
fi
if command -v hailortcli >/dev/null && hailortcli fw-control identify 2>/dev/null \
  | grep -a -q 'Device Architecture: HAILO8L'; then
  printf 'hailo=hailo8l-ready\n'
else
  printf 'hailo=unavailable\n'
fi
