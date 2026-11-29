#!/usr/bin/env bash
# Instalacja dla bieżącego użytkownika, bez roota (dowolna dystrybucja). Paczki systemowe: patrz README.
set -euo pipefail
cd "$(dirname "$0")"

missing=()
command -v gpu-screen-recorder >/dev/null || missing+=("gpu-screen-recorder")
command -v ffmpeg >/dev/null || missing+=("ffmpeg")
command -v pactl >/dev/null || missing+=("pactl (pulseaudio-utils / libpulse)")
python3 -c 'import gi; gi.require_version("Gtk","4.0"); gi.require_version("Adw","1"); from gi.repository import Gtk, Adw' 2>/dev/null \
  || missing+=("PyGObject + GTK 4 + libadwaita")
python3 -c 'import ctypes.util, sys; sys.exit(0 if ctypes.util.find_library("mpv") else 1)' || missing+=("libmpv")
if ((${#missing[@]})); then
  printf 'Missing dependencies:\n'; printf '  - %s\n' "${missing[@]}"; exit 1
fi
id -nG | grep -qw input || echo "Note: add yourself to the 'input' group for the global hotkey: sudo usermod -aG input \$USER"

# sprzątanie po dawnej nazwie (Klipiarka); ustawienia przenosi sama aplikacja
if [ -e "$HOME/.config/systemd/user/klipiarka.service" ]; then
  systemctl --user disable --now klipiarka.service 2>/dev/null || true
  rm -f "$HOME/.config/systemd/user/klipiarka.service" "$HOME/.local/bin/klipiarka" \
        "$HOME/.local/share/applications/klipiarka.desktop" "$HOME/.local/share/icons/hicolor/scalable/apps/klipiarka.svg"
  rm -rf "$HOME/.local/share/klipiarka"
fi

make install PREFIX="$HOME/.local" SYSTEMD_USER_DIR="$HOME/.config/systemd/user" >/dev/null
systemctl --user daemon-reload
systemctl --user enable --now backtape.service
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
echo "Installed. Backtape records in the background; Alt+F8 saves a clip. Open it from the app menu."
