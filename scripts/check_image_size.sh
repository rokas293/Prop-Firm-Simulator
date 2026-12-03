#!/usr/bin/env bash
# Fail if a local image is over its size budget, and always print its size. Used by CI and the Jenkinsfile.
#   usage: scripts/check_image_size.sh IMAGE BUDGET_MB
# The size is the sum of the layer sizes in decimal MB (what `docker image ls` shows on the Actions runners). The sum
# is used because `docker image inspect` reports a compressed size on daemons with the containerd image store.
set -euo pipefail
image=${1:?usage: check_image_size.sh IMAGE BUDGET_MB}
budget_mb=${2:?usage: check_image_size.sh IMAGE BUDGET_MB}
layers="$(docker history --human=false --format '{{.Size}}' "$image")"
bytes="$(awk '{ total += $1 } END { printf "%.0f", total }' <<<"$layers")"
mb="$(awk -v b="$bytes" 'BEGIN { printf "%.1f", b / 1000000 }')"
line="$image: $mb MB ($bytes bytes), budget $budget_mb MB"
echo "$line"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$line" >> "$GITHUB_STEP_SUMMARY"; fi
if [ "$bytes" -gt $((budget_mb * 1000000)) ]; then
  echo "ERROR: $image is over its size budget" >&2
  exit 1
fi
