#!/usr/bin/env bash
# MEH. on a fresh mini PC (Ubuntu 26.04 server, one user, the TV on HDMI):
#
#   git clone https://github.com/jamesreader/meh ~/meh-src && ~/meh-src/deploy/install.sh --kiosk
#
# 1. packages (sudo): mpv + libmpv, Qt 6 WebEngine (the native shell), PipeWire, Python, Node (the
#    UI build); with --kiosk also Xorg, matchbox and unclutter for the TV session
# 2. builds everything from this clone into ~/meh and starts mehd as a user service (make install)
# 3. lingering, so mehd runs without anyone logged in; the input group, for the remote's buttons
# 4. --kiosk: tty1 logs in by itself and starts X with the MEH. UI (deploy/kiosk/meh-x.sh);
#    touch ~/.no-kiosk to get the console back
# Then: put the box's settings in ~/.config/meh/env (see deploy/env.example), reboot, and link Plex
# with the code on the TV. Later updates: deploy/update.sh (deploy-by-git).
set -euo pipefail
cd "$(dirname "$0")/.."
REPO=$(pwd)
KIOSK=0
for a in "$@"; do
  case "$a" in
    --kiosk) KIOSK=1 ;;
    *) echo "usage: $0 [--kiosk]" >&2; exit 2 ;;
  esac
done

say() { printf '\n== %s\n' "$*"; }
# An AMD GPU, by PCI vendor id (1002) on a display-class device. Not by name: "VGA compatible
# controller" contains "ati", so matching "ATI" case-insensitively took every GPU for AMD and
# forced the amdgpu driver on Intel and NVIDIA boxes (found on a clean VM, 2026-12-16).
amd_gpu() { lspci -nn 2>/dev/null | grep -E '\[03[0-9a-f]{2}\]' | grep -q '\[1002:'; }
run_root() { echo "+ sudo $*"; sudo "$@"; }

say "1/5 packages"
pkgs=(git curl rsync make python3 python3-venv mpv libmpv-dev pkg-config cmake ninja-build g++
      qt6-webengine-dev qml6-module-qtwebengine qml6-module-qtquick qml6-module-qtquick-window
      pipewire pipewire-bin wireplumber x11-xserver-utils nodejs npm)
if [ $KIOSK = 1 ]; then
  pkgs+=(xserver-xorg-core xserver-xorg-input-libinput xinit xauth matchbox-window-manager unclutter-xfixes)
  if amd_gpu; then pkgs+=(xserver-xorg-video-amdgpu); fi
fi
run_root apt-get update -q
run_root apt-get install -y --no-install-recommends "${pkgs[@]}"

say "2/5 build and install into ~/meh"
make setup
make install

say "3/5 run without a login; the remote's buttons"
run_root loginctl enable-linger "$USER"
id -nG "$USER" | grep -qw input || run_root usermod -aG input,video,render "$USER"
if [ ! -e "$HOME/.config/meh/env" ]; then
  install -D -m 600 "$REPO/deploy/env.example" "$HOME/.config/meh/env"
  echo "Wrote ~/.config/meh/env from deploy/env.example: fill in what this box has."
fi

if [ $KIOSK = 1 ]; then
  say "4/5 the TV session"
  if amd_gpu; then
    run_root install -d /etc/X11/xorg.conf.d
    printf 'Section "Device"\n    Identifier "AMD"\n    Driver "amdgpu"\n    Option "TearFree" "true"\nEndSection\n' \
      | sudo tee /etc/X11/xorg.conf.d/20-amdgpu.conf >/dev/null
  fi
  run_root install -d /etc/systemd/system/getty@tty1.service.d
  printf '[Service]\nExecStart=\nExecStart=-/usr/sbin/agetty --autologin %s --noreset --noclear - ${TERM}\n' "$USER" \
    | sudo tee /etc/systemd/system/getty@tty1.service.d/autologin.conf >/dev/null
  if ! grep -q "meh-x.sh" "$HOME/.profile" 2>/dev/null; then
    cat >> "$HOME/.profile" <<'PROFILE'

# MEH. kiosk (deploy/install.sh --kiosk): on the tty1 autologin, X with the MEH. UI. SSH logins
# skip this. To get the console back: touch ~/.no-kiosk, then restart getty@tty1.
if [ "$(tty)" = /dev/tty1 ] && [ -z "${DISPLAY:-}" ] && [ ! -e "$HOME/.no-kiosk" ] && command -v startx >/dev/null; then
  mkdir -p "$HOME/.cache"
  startx "$HOME/meh/deploy/kiosk/meh-x.sh" -- vt1 -keeptty >>"$HOME/.cache/meh-x.log" 2>&1
  sleep 5
  exit  # X ending logs tty1 out, and the autologin starts it again
fi
PROFILE
  fi
  systemctl --user enable -q meh-ui
else
  say "4/5 the TV session: skipped (run with --kiosk on a box that's only for MEH.)"
fi

say "5/5 done"
echo "Next: fill in ~/.config/meh/env, reboot, and link Plex with the code on the TV."
