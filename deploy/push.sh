#!/bin/sh
# Puts this build (make ui vendor buildinfo, already run) on every MEH. box at once, the same way on each:
#
#   deploy/push.sh lilfucker local     # `make deploy` passes DEPLOY_HOSTS from deploy.local
#
# A host is an ssh name, or "local" for this machine (~/meh here; `make install` is `push.sh local`).
# First every box is checked (same Python minor version as the build, for build/vendor) and waited on
# until nobody is using it (deploy/wait-idle.sh; MEH_DEPLOY_NOW=1 skips the wait). Only then does
# any box change, so they all run the same build: James, 2026-12-19, "make sure all changes get
# deployed to both boxes at the same time".
set -eu
cd "$(dirname "$0")/.."
[ $# -gt 0 ] || { echo "usage: $0 HOST... (an ssh host, or local)" >&2; exit 2; }

on() {  # on HOST CMD: run a shell command on the box
  if [ "$1" = local ]; then sh -c "$2"; else ssh -o BatchMode=yes "$1" "$2"; fi
}
to() {  # to HOST: rsync's destination prefix for ~/meh on the box
  if [ "$1" = local ]; then echo "$HOME/meh"; else echo "$1:meh"; fi
}

# the Python build/vendor was built with (make passes PY)
here=$("${PY:-backend/.venv/bin/python}" -c 'import sys; print(*sys.version_info[:2])')
for h in "$@"; do
  there=$(on "$h" "python3 -c 'import sys; print(*sys.version_info[:2])'")
  [ "$here" = "$there" ] || { echo "$h: Python $there, but the build is $here: build/vendor won't load there."; exit 1; }
done

# nobody using any of them: nothing playing, and no press for 5 min (or the screensaver up, or the TV off)
for h in "$@"; do
  echo "== $h"
  if [ "$h" = local ]; then MEH_DEPLOY_NOW="${MEH_DEPLOY_NOW:-}" sh deploy/wait-idle.sh
  else ssh -o BatchMode=yes "$h" "MEH_DEPLOY_NOW=${MEH_DEPLOY_NOW:-} sh -s" < deploy/wait-idle.sh; fi
done

for h in "$@"; do
  d=$(to "$h")
  on "$h" 'mkdir -p ~/meh/frontend ~/.config/systemd/user ~/.config/meh'
  rsync -az --delete --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude '*.egg-info' \
    --exclude tests backend/ "$d/backend/"
  rsync -az --delete frontend/dist/ "$d/frontend/dist/"
  rsync -az --delete build/vendor/ "$d/vendor/"
  rsync -az --delete deploy/ "$d/deploy/"
  rsync -az --delete --exclude build shell/ "$d/shell/"
  rsync -az build/BUILD "$d/BUILD"
done

# builds the native shell (when its packages are there), installs the units, restarts mehd
for h in "$@"; do
  echo "== $h: $(cat build/BUILD)"
  on "$h" 'sh ~/meh/deploy/finish.sh'
done
echo "MEH. $(cut -d' ' -f1 build/BUILD) is on: $*. A UI already up reloads itself, where it was, once nobody is using it."
