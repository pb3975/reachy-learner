#!/usr/bin/env bash
# Deploy one exact committed snapshot to the Pi without repository credentials.
#
# Usage: deploy/pi/deploy_snapshot.sh <user@host> [git-ref]
#
# The laptop side archives the ref with `git archive` (so the export-subst
# revision marker is filled in), streams it over existing strict-host-key SSH,
# and the Pi side backs up the learner database, keeps the previous checkout
# for rollback, reuses the existing virtual environment, syncs the frozen
# lockfile, installs the reviewed unit files, restarts the service, and
# verifies that /health reports the expected commit.
set -euo pipefail

target=${1:?usage: deploy_snapshot.sh <user@host> [git-ref]}
ref=${2:-HEAD}
deploy_user=${target%@*}
if [ "$deploy_user" = "$target" ] || ! [[ "$deploy_user" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
  echo "Deployment target must begin with a valid Linux user and @, for example reachy@pi.local" >&2
  exit 2
fi
# The Pi speaks through Piper, so the voice extra is part of the default set;
# a sync without it silently uninstalls piper-tts from the reused venv.
extras=${REACHY_DEPLOY_EXTRAS:-reachy-hardware,reachy-voice}

commit=$(git rev-parse --verify "${ref}^{commit}")
if [ "$ref" = "HEAD" ] && [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Refusing to deploy: tracked files have uncommitted changes" >&2
  exit 1
fi
echo "Deploying commit ${commit} to the Pi"

ssh_opts=(-o StrictHostKeyChecking=yes -o BatchMode=yes -o ConnectTimeout=10)

git archive --format=tar "$commit" \
  | ssh "${ssh_opts[@]}" "$target" \
    'rm -rf /tmp/reachy-learning-buddy.new && mkdir -m 0700 /tmp/reachy-learning-buddy.new && tar -x -C /tmp/reachy-learning-buddy.new'

# The commit hash and extras are deliberately expanded on the laptop side.
# shellcheck disable=SC2029
ssh "${ssh_opts[@]}" "$target" \
  "REACHY_DEPLOY_COMMIT=${commit} REACHY_DEPLOY_EXTRAS=${extras} REACHY_DEPLOY_USER=${deploy_user} bash -s" <<'REMOTE'
set -euo pipefail
app_dir=/opt/reachy-learning-buddy
user_home=$(getent passwd "$REACHY_DEPLOY_USER" | awk -F: 'NR == 1 { print $6 }')
if [ -z "$user_home" ] || [[ "$user_home" != /* ]]; then
  echo "Could not resolve an absolute home directory for $REACHY_DEPLOY_USER" >&2
  exit 2
fi
state_dir="$user_home/.local/share/reachy-learning-buddy"
uv_bin="$user_home/.local/bin/uv"
new=/tmp/reachy-learning-buddy.new
marker=$(cat "$new/src/reachy_learning/DEPLOYED_REVISION")
if [ "$marker" != "$REACHY_DEPLOY_COMMIT" ]; then
  echo "Snapshot marker does not match the expected commit" >&2
  exit 1
fi

# Consistent, restrictive learner-database backup through SQLite's backup API.
stamp=$(date -u +%Y%m%dT%H%M%SZ)
python3 - "$state_dir/data/reachy_learning.db" "$state_dir/backups/reachy_learning-${stamp}.db" <<'PY'
import os, sqlite3, sys
source, destination = sys.argv[1], sys.argv[2]
if os.path.exists(source):
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    with sqlite3.connect(source) as live, sqlite3.connect(destination) as copy:
        live.backup(copy)
    print(f"database backup written: {os.path.basename(destination)}")
else:
    print("no learner database yet; nothing to back up")
PY

sudo -n systemctl stop "reachy-learning-buddy@${REACHY_DEPLOY_USER}.service" || true
if [ -d "$app_dir" ]; then
  sudo -n rm -rf "${app_dir}.prev"
  sudo -n mv "$app_dir" "${app_dir}.prev"
  if [ -d "${app_dir}.prev/.venv" ]; then
    sudo -n mv "${app_dir}.prev/.venv" "$new/.venv"
  fi
fi
sudo -n chown -R "$REACHY_DEPLOY_USER:$REACHY_DEPLOY_USER" "$new"
sudo -n chmod 0700 "$new"
sudo -n mv "$new" "$app_dir"

extra_args=()
IFS=',' read -r -a extra_list <<<"$REACHY_DEPLOY_EXTRAS"
for extra in "${extra_list[@]}"; do
  [ -n "$extra" ] && extra_args+=(--extra "$extra")
done
(cd "$app_dir" && UV_CACHE_DIR="$state_dir/uv-cache" "$uv_bin" sync --group dev --frozen "${extra_args[@]}")

for unit in reachy-learning-buddy@.service; do
  if ! sudo -n cmp -s "$app_dir/deploy/pi/$unit" "/etc/systemd/system/$unit"; then
    sudo -n install -m 0644 -o root -g root "$app_dir/deploy/pi/$unit" "/etc/systemd/system/$unit"
    echo "installed updated unit: $unit"
  fi
done
sudo -n systemctl daemon-reload
sudo -n systemctl start "reachy-learning-buddy@${REACHY_DEPLOY_USER}.service"

for _ in $(seq 1 40); do
  if health=$(curl --fail --silent --max-time 2 http://127.0.0.1:8042/health 2>/dev/null); then
    break
  fi
  sleep 0.5
done
if [ -z "${health:-}" ]; then
  echo "Service did not answer on loopback; previous checkout kept at ${app_dir}.prev" >&2
  exit 1
fi
deployed=$(printf '%s' "$health" | sed -n 's/.*"source_commit":"\([0-9a-f]\{40\}\)".*/\1/p')
if [ "$deployed" != "$REACHY_DEPLOY_COMMIT" ]; then
  echo "Running service reports a different commit; previous checkout kept at ${app_dir}.prev" >&2
  exit 1
fi
echo "deployed and verified: ${deployed}"
REMOTE
