#!/bin/sh
# MEH. on a desktop (KDE on lostandfound, 2026-12-19), from the app menu: deploy/meh.desktop.
# mehd is a user service written for the TV box's X session (DISPLAY=:0, ~/.Xauthority); on a
# Wayland desktop :0 is Xwayland, whose cookie file changes every login. Letting this same user in
# without the cookie gives mehd's window switch and the player the screen, for this session only.
# The UI runs on X too (QT_QPA_PLATFORM=xcb), so the switch sees it as it does on the TV box.
# Full screen like the TV; Alt+F4 closes it. mehd keeps running either way.
set -eu
command -v xhost >/dev/null && xhost "+si:localuser:$(id -un)" >/dev/null 2>&1 || true
QT_QPA_PLATFORM=xcb exec "$(dirname "$0")/meh-ui.sh"
