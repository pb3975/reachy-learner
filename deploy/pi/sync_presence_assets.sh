#!/usr/bin/env bash
# Ship the reviewed move catalog and the pinned face model to the Pi's private
# data directory, the same way the voice cache is shipped: rsync over the
# existing strict-host-key SSH session, nothing downloaded on the Pi.
#
# Usage: deploy/pi/sync_presence_assets.sh <user@host> [moves-dir] [models-dir]
set -euo pipefail

target=${1:?usage: sync_presence_assets.sh <user@host> [moves-dir] [models-dir]}
moves=${2:-data/moves}
models=${3:-data/models}
deploy_user=${target%@*}
if [ "$deploy_user" = "$target" ] || ! [[ "$deploy_user" =~ ^[a-z_][a-z0-9_-]*$ ]]; then
  echo "Target must begin with a valid Linux user and @, for example reachy@pi.local" >&2
  exit 2
fi
model_file=face_detection_yunet_2026may.onnx
expected_sha=ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0

if [ ! -f "$moves/index.json" ]; then
  echo "No move catalog at $moves/index.json; run scripts/build_move_catalog.py first" >&2
  exit 1
fi
if [ ! -f "$models/$model_file" ]; then
  echo "No face model at $models/$model_file; run scripts/build_move_catalog.py first" >&2
  exit 1
fi
actual_sha=$(sha256sum "$models/$model_file" | cut -d' ' -f1)
if [ "$actual_sha" != "$expected_sha" ]; then
  echo "Face model hash mismatch: $actual_sha" >&2
  exit 1
fi

ssh_cmd="ssh -o StrictHostKeyChecking=yes -o BatchMode=yes -o ConnectTimeout=10"
# shellcheck disable=SC2029
$ssh_cmd "$target" "user_home=\$(getent passwd '$deploy_user' | awk -F: 'NR == 1 { print \$6 }'); test -n \"\$user_home\" && install -d -m 0700 \"\$user_home/.local/share/reachy-learning-buddy/moves\" \"\$user_home/.local/share/reachy-learning-buddy/models\""
state_dir=$($ssh_cmd "$target" "getent passwd '$deploy_user' | awk -F: 'NR == 1 { print \$6 }'" | sed -n '1p')
if [ -z "$state_dir" ] || [[ "$state_dir" != /* ]]; then
  echo "Could not resolve an absolute home directory for $deploy_user" >&2
  exit 2
fi
state_dir="$state_dir/.local/share/reachy-learning-buddy"
rsync -a --delete --chmod=D0700,F0600 -e "$ssh_cmd" "$moves/" "$target:$state_dir/moves/"
rsync -a --chmod=D0700,F0600 -e "$ssh_cmd" "$models/$model_file" "$target:$state_dir/models/$model_file"
# shellcheck disable=SC2029
$ssh_cmd "$target" "cd $state_dir && sha256sum models/$model_file && ls moves | wc -l"
echo "shipped: moves → $state_dir/moves, model → $state_dir/models/$model_file"
