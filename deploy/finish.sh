#!/bin/sh
# The last step of every install, on the box itself: build the native shell (when its packages are
# there), install the user units, and (re)start mehd. `make deploy` runs it over ssh after copying
# the files; `make install` (deploy-by-git, on the box) runs it directly. Never starts the UI on
# the TV: that's a choice made at the TV (systemctl --user start meh-ui).
set -eu
MEH_HOME="${MEH_HOME:-$HOME/meh}"

cd "$MEH_HOME/shell"
if command -v cmake >/dev/null && pkg-config --exists mpv && [ -e /usr/lib/x86_64-linux-gnu/cmake/Qt6WebEngineQuick ]; then
  cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release >/dev/null && ninja -C build -j "${MEH_BUILD_JOBS:-4}" >/dev/null && echo "meh-shell built"
else
  echo "meh-shell: not built (needs the Qt 6 WebEngine and libmpv packages: deploy/install.sh installs them)"
fi

if [ -n "${MEH_NO_SERVICES:-}" ]; then
  echo "MEH_NO_SERVICES set: units not installed, mehd not started"
  exit 0
fi
mkdir -p "$HOME/.config/systemd/user" "$HOME/.config/meh"
install -m 644 "$MEH_HOME/deploy/mehd.service" "$MEH_HOME/deploy/meh-ui.service" "$HOME/.config/systemd/user/"
# MEH. in a desktop's app menu (a box with a desktop, not only a TV: deploy/meh-desktop.sh)
install -D -m 644 "$MEH_HOME/deploy/meh.desktop" "$HOME/.local/share/applications/meh.desktop"
systemctl --user daemon-reload
systemctl --user enable -q mehd
systemctl --user restart mehd
i=0
until curl -fsS 127.0.0.1:8765/api/health >/dev/null 2>&1 || [ $i -ge 20 ]; do i=$((i + 1)); sleep 1; done
systemctl --user is-active mehd
curl -fsS 127.0.0.1:8765/api/health
echo
