#!/usr/bin/env bash
# Instalacja dla bieżącego użytkownika, bez roota (dowolna dystrybucja). Paczki systemowe: patrz README.
set -euo pipefail
cd "$(dirname "$0")"

check_deps() {
  missing=()
  command -v gpu-screen-recorder >/dev/null || missing+=("gpu-screen-recorder")
  command -v ffmpeg >/dev/null || missing+=("ffmpeg")
  command -v pactl >/dev/null || missing+=("pactl")
  command -v make >/dev/null || missing+=("make")
  python3 -c 'import gi; gi.require_version("Gtk","4.0"); gi.require_version("Adw","1"); from gi.repository import Gtk, Adw' 2>/dev/null \
    || missing+=("PyGObject + GTK 4 + libadwaita")
  python3 -c 'import ctypes.util, sys; sys.exit(0 if ctypes.util.find_library("mpv") else 1)' || missing+=("libmpv")
}

# Brakujące zależności instalujemy menedżerem pakietów dystrybucji. gpu-screen-recorder osobno,
# bo nie każda dystrybucja go ma – wtedy tylko podpowiedź zamiast przerwania instalacji.
install_deps() {
  local sudo=""; [ "$(id -u)" -eq 0 ] || sudo="sudo"
  if command -v pacman >/dev/null; then
    # Arch nie wspiera częściowych aktualizacji, więc -Syu; w terminalu pacman pyta o zgodę
    local yes=""; [ -t 0 ] || yes="--noconfirm"
    $sudo pacman -Syu --needed $yes python-gobject gtk4 libadwaita mpv ffmpeg libpulse libnotify make
    $sudo pacman -S --needed $yes gpu-screen-recorder 2>/dev/null \
      || echo "gpu-screen-recorder is not in your repositories: install it from the AUR (e.g. yay -S gpu-screen-recorder)."
  elif command -v dnf >/dev/null; then
    $sudo dnf install -y python3-gobject gtk4 libadwaita mpv-libs ffmpeg-free pulseaudio-utils libnotify make
    { $sudo dnf install -y dnf-plugins-core && $sudo dnf copr enable -y brycensranch/gpu-screen-recorder-git \
      && $sudo dnf install -y gpu-screen-recorder; } || echo "Could not install gpu-screen-recorder from COPR."
  elif command -v apt-get >/dev/null; then
    $sudo apt-get update
    $sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 libmpv2 ffmpeg pulseaudio-utils libnotify-bin make
    command -v gpu-screen-recorder >/dev/null \
      || echo "gpu-screen-recorder is not packaged for Debian/Ubuntu: build it from https://git.dec05eba.com/gpu-screen-recorder/about/"
  elif command -v zypper >/dev/null; then
    $sudo zypper install -y python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 libmpv2 ffmpeg pulseaudio-utils libnotify-tools make
    command -v gpu-screen-recorder >/dev/null \
      || echo "gpu-screen-recorder is not in your repositories: build it from https://git.dec05eba.com/gpu-screen-recorder/about/"
  else
    echo "Unknown package manager. Install these yourself:"; printf '  - %s\n' "${missing[@]}"; exit 1
  fi
}

check_deps
if ((${#missing[@]})); then
  echo "Installing missing dependencies: ${missing[*]}"
  install_deps
  check_deps
  if ((${#missing[@]})); then
    echo "Still missing:"; printf '  - %s\n' "${missing[@]}"; exit 1
  fi
fi
[ "${1:-}" = "--deps-only" ] && { echo "Dependencies OK."; exit 0; }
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
