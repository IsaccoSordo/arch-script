# Auto-start Hyprland via uwsm (proper systemd user session)
if [[ -z $WAYLAND_DISPLAY && $(tty) = /dev/tty1 ]]; then
  if command -v uwsm &>/dev/null && uwsm check may-start 2>/dev/null; then
    exec uwsm start hyprland-uwsm.desktop
  else
    # HYPRLAND_CONFIG is exported by HyDE's uwsm env drop-in, which this
    # branch skips. HyDE's entry point is hyde.lua; ~/.config/hypr/hyprland.lua
    # is loaded *by* it and is not startable on its own. Without -c you get a
    # bare session: black screen, cursor, nothing else.
    exec Hyprland -c "${XDG_DATA_HOME:-$HOME/.local/share}/hypr/hyde.lua"
  fi
fi
