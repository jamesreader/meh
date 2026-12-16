#!/bin/sh
# The TV's picture in one command, through mehd (which works the TV's own menu: mehd/tv/picture.py).
#   tv-picture.sh night | day             the presets (Settings > TV picture)
#   tv-picture.sh backlight 40            an exact number, 0-100 (also: brightness 50)
#   tv-picture.sh backlight +10           up or down from where it is
#   tv-picture.sh save night              what MEH. last set becomes the night preset
# On the box, or from anywhere: ssh tvbox meh/deploy/tv-picture.sh night  (MEH_URL to point elsewhere)
set -eu
URL="${MEH_URL:-http://127.0.0.1:8765}"
case "${1:-}" in
  night|day) body="{\"preset\":\"$1\"}" ;;
  save) body="{\"save_as\":\"${2:?night or day}\"}" ;;
  backlight|brightness)
    v="${2:?a number, or +N / -N}"
    case "$v" in
      +*|-*) body="{\"step\":\"$1\",\"delta\":$v}" ;;
      *) body="{\"$1\":$v}" ;;
    esac ;;
  *) sed -n '3,7p' "$0"; exit 2 ;;
esac
curl -fsS -X POST -H "Content-Type: application/json" -d "$body" "$URL/api/tv/picture" \
  | python3 -c 'import sys, json; v = json.load(sys.stdin)["values"]; print(", ".join(f"{k} {x}" for k, x in v.items()) or "done")'
