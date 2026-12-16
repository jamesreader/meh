#!/usr/bin/env bash
# Spike A: does stock mpv decode 4K HEVC 10-bit with zero-copy VA-API (hwdec=vaapi, not
# vaapi-copy) on the TV box, without dropping frames? Run on the box inside the kiosk's X session:
#   DISPLAY=:0 spikes/mpv-zerocopy.sh <plex-direct-play-url-or-file> [seconds]
# Needs `mpv` from the distro (EGL-capable). Prints the decode path and the drop counters.
set -euo pipefail
src=${1:?usage: $0 <url-or-file> [seconds]}
secs=${2:-60}
log=$(mktemp --suffix=.log)
mpv --no-config --fs --hwdec=vaapi --vo=gpu-next --length="$secs" \
    --msg-level=vd=v,vo=v,cplayer=v --log-file="$log" "$src" || true
echo "--- decode path"
grep -E "Using hardware decoding|Using software decoding|Could not create device" "$log" | head -3
echo "--- frame drops (decoder / output)"
grep -iE "dropped|Drop" "$log" | tail -3 || true
echo "full log: $log"
