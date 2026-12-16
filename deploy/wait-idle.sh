#!/bin/sh
# Before a deploy restarts mehd (or `make install` does, from deploy/update.sh): wait until nobody
# is using MEH. That means nothing playing, and no press on the remote for 5 minutes, or the
# screensaver up, or the TV off, or no UI open (mehd's /api/idle decides). A restart mid-search
# kicked James back to Home (2026-12-16). Runs on the box: `make deploy` pipes it over ssh.
#
#   MEH_DEPLOY_NOW=1   don't wait (`make deploy NOW=1`)
#   MEH_IDLE_MAX_S     give up after this long, without deploying (default 6 hours)
set -u
[ -n "${MEH_DEPLOY_NOW:-}" ] && { echo "Not waiting for idle (NOW=1)."; exit 0; }
max=${MEH_IDLE_MAX_S:-21600}
start=$(date +%s)
said=""
while :; do
  out=$(curl -sS -w '\n%{http_code}' 127.0.0.1:8765/api/idle 2>/dev/null)
  code=$(printf '%s' "$out" | tail -n 1)
  body=$(printf '%s' "$out" | sed '$d')
  case "$code" in
    000) echo "mehd isn't running: nothing to interrupt."; exit 0 ;;
    404)  # a mehd from before /api/idle: the best it can say is whether something plays
      if curl -fsS 127.0.0.1:8765/api/health | grep -q '"playing": *null'; then
        echo "mehd predates /api/idle; nothing is playing."; exit 0
      fi
      why="playing" ;;
    200)
      why=$(printf '%s' "$body" | sed -n 's/.*"why": *"\([^"]*\)".*/\1/p')
      if printf '%s' "$body" | grep -q '"idle": *true'; then
        echo "Idle: $why."; exit 0
      fi ;;
    *) why="mehd answered $code" ;;
  esac
  waited=$(( $(date +%s) - start ))
  if [ "$waited" -ge "$max" ]; then
    echo "Still in use after $((waited / 60)) min ($why): not deploying. NOW=1 deploys anyway."
    exit 1
  fi
  # say what we're waiting on at first, then every 10 minutes
  if [ -z "$said" ] || [ $((waited % 600)) -lt 15 ]; then
    echo "Waiting for MEH. to be idle ($why)…"
    said=1
  fi
  sleep 15
done
