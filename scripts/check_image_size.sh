#!/usr/bin/env bash
# Fail if a local image is over its size budget, and always print its size. Used by CI and the Jenkinsfile.
#   usage: scripts/check_image_size.sh IMAGE BUDGET_MB
# The size is what `docker image ls` prints (3 significant digits, decimal MB), the figure the slimming work quotes.
# On daemons with the containerd image store (the Actions runners) it counts the compressed layers as well as the
# unpacked ones; a daemon with the classic store prints less, so the budget is only meaningful on one kind of daemon.
set -euo pipefail
image=${1:?usage: check_image_size.sh IMAGE BUDGET_MB}
budget_mb=${2:?usage: check_image_size.sh IMAGE BUDGET_MB}
size="$(docker image ls --format '{{.Size}}' "$image")"
mb="$(awk -v s="$size" 'BEGIN {
  f["kB"] = 0.001; f["MB"] = 1; f["GB"] = 1000
  u = s; sub(/^[0-9.]+/, "", u)
  if (s !~ /^[0-9]/ || !(u in f)) exit 1
  printf "%.1f", (s + 0) * f[u]
}')" || { echo "ERROR: no size for local image $image (docker image ls printed '$size')" >&2; exit 1; }
line="$image: $size ($mb MB), budget $budget_mb MB"
echo "$line"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$line" >> "$GITHUB_STEP_SUMMARY"; fi
if awk -v a="$mb" -v b="$budget_mb" 'BEGIN { exit !(a > b) }'; then
  echo "ERROR: $image is over its size budget" >&2
  exit 1
fi
