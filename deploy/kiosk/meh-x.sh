#!/usr/bin/env bash
# The TV's X session on a MEH.-only box (deploy/install.sh --kiosk): no blanking, no title bars,
# the idle cursor hidden, a watcher for the TV coming and going, and the MEH. UI. Started by startx
# from ~/.profile on the tty1 autologin. Same recipe as lilfucker's Plex HTPC kiosk (plain Xorg
# + matchbox), which has been solid there.
xset s off -dpms s noblank
unclutter --timeout 3 &

# The TV can be off or on another input at boot, so Xorg may start with no screen; its EDID also
# changes when the TV's HDMI mode changes. Every 3 s, read the cached RandR state (--current does
# not re-probe: no flicker) and run --auto when the output is connected with no mode or its EDID
# changed. MEH_TV_OUTPUT names the output; otherwise the first connected HDMI one.
out="${MEH_TV_OUTPUT:-}"
[ -n "$out" ] || out=$(xrandr --current | awk '/^HDMI[^ ]* connected/{print $1; exit}')
[ -n "$out" ] || out=HDMI-A-0
tv_edid() { awk -v o="$out" '$1==o{on=1;next} /^[A-Za-z]/{on=0} on&&/EDID:/{e=1;next} on&&e&&/^\t\t[0-9a-f]+$/{print;next} {e=0}'; }
watch_tv() {
  local st last="" now
  while sleep 3; do
    st=$(xrandr --current --verbose 2>/dev/null) || continue
    now=$(printf '%s\n' "$st" | tv_edid | md5sum)
    if printf '%s\n' "$st" | grep -qE "^$out connected( primary)? \\(" || { [ -n "$last" ] && [ "$now" != "$last" ]; }; then
      echo "$(date -Is) $out appeared or changed: xrandr --auto"
      xrandr --output "$out" --auto
    fi
    last=$now
  done
}
watch_tv &

# mehd and the UI are user services: tell them where the screen is, then show the UI.
systemctl --user import-environment DISPLAY XAUTHORITY
systemctl --user start meh-ui
exec matchbox-window-manager -use_titlebar no
