#!/bin/sh
# Opens the MEH. UI full screen on the TV, next to Plex HTPC (which keeps running).
# Started by meh-ui.service; uses the first browser it finds. WM_CLASS "meh-ui" and the page
# title "MEH." are how the Plex HTPC / MEH. switch finds this window.
set -eu
URL="${MEH_UI_URL:-http://127.0.0.1:8765/}"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/meh"

# wait for mehd, so the first thing on screen isn't a connection error
i=0
until curl -fsS -o /dev/null "${URL%/}/api/health" 2>/dev/null || [ $i -ge 30 ]; do i=$((i + 1)); sleep 1; done

# The native shell (shell/, PLAN.md Phase 2), once `make deploy` has built it here: the video
# and the UI in one window, the controls drawn over the movie. MEH_NO_SHELL=1 skips it.
shell="$HOME/meh/shell/build/meh-shell"
if [ -x "$shell" ] && [ -z "${MEH_NO_SHELL:-}" ]; then
  MEH_UI_URL="${URL%/}/?shell=1" exec "$shell"
fi

for b in chromium chromium-browser google-chrome-stable google-chrome; do
  bin=$(command -v "$b" 2>/dev/null) || continue
  case "$(readlink -f "$bin")" in
    /snap/*|/usr/bin/snap) profile="$HOME/snap/chromium/common/meh-ui" ;;  # a snap can only write here
    *) profile="$STATE/chromium" ;;
  esac
  mkdir -p "$profile"
  exec "$bin" --kiosk --app="$URL" --class=meh-ui --user-data-dir="$profile" \
    --no-first-run --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
    --disable-features=Translate --password-store=basic --autoplay-policy=no-user-gesture-required
done

if command -v firefox >/dev/null 2>&1; then
  mkdir -p "$STATE/firefox"
  exec firefox --kiosk --new-instance --class meh-ui --profile "$STATE/firefox" "$URL"
fi

if command -v cog >/dev/null 2>&1; then
  exec cog --platform=x11 "$URL"
fi

echo "meh-ui: no browser found. Install one, e.g.: sudo snap install chromium" >&2
exit 1
