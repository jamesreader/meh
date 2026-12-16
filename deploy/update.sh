#!/bin/sh
# Deploy-by-git: bring the box up to the latest main and install it. Run on the box, in the clone
# deploy/install.sh made (~/meh-src). `--check` only says whether there's anything new.
set -eu
cd "$(dirname "$0")/.."
git fetch -q origin main
here=$(git rev-parse --short HEAD)
there=$(git rev-parse --short origin/main)
if [ "$here" = "$there" ]; then
  echo "MEH. is up to date ($here)."
  exit 0
fi
echo "New on main: $here -> $there"
git log --oneline --no-decorate HEAD..origin/main | sed 's/^/  /'
[ "${1:-}" = "--check" ] && exit 0
git merge -q --ff-only origin/main
# builds, then waits for nobody to be using MEH. before it restarts anything (deploy/wait-idle.sh);
# `deploy/update.sh` with MEH_DEPLOY_NOW=1 doesn't wait
make install NOW="${MEH_DEPLOY_NOW:-}"
