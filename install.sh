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

GSR_VERSION=6.2.0
GSR_REPO=https://repo.dec05eba.com/gpu-screen-recorder
VK_HEADERS=v1.4.369

# gpu-screen-recorder ze źródeł (Debian, Ubuntu, openSUSE go nie mają). -Dffmpeg_static=true buduje
# własny FFmpeg z poprawkami autora, więc działa niezależnie od wersji FFmpeg w systemie (jak wersja Flatpak).
build_gsr() {
  local sudo="$1" dir
  echo "Building gpu-screen-recorder $GSR_VERSION from source (this takes a few minutes)..."
  dir=$(mktemp -d)
  git clone --quiet --depth 1 --branch "$GSR_VERSION" "$GSR_REPO" "$dir/gsr"
  local pcpath="${PKG_CONFIG_PATH:-}"
  if ! pkg-config --atleast-version=1.3.277 vulkan 2>/dev/null; then
    # FFmpeg 9 potrzebuje nowszych nagłówków Vulkan niż np. Ubuntu 24.04 – tylko na czas budowania, w katalogu tymczasowym
    git clone --quiet --depth 1 --branch "$VK_HEADERS" https://github.com/KhronosGroup/Vulkan-Headers "$dir/vkh"
    mkdir -p "$dir/pc"
    printf 'includedir=%s\nName: vulkan\nDescription: Vulkan headers\nVersion: %s\nLibs: -lvulkan\nCflags: -I${includedir}\n' \
      "$dir/vkh/include" "${VK_HEADERS#v}" > "$dir/pc/vulkan.pc"
    pcpath="$dir/pc${pcpath:+:$pcpath}"
  fi
  if ! (export PKG_CONFIG_PATH="$pcpath"; cd "$dir/gsr" && meson setup build --prefix=/usr --buildtype=release -Dstrip=true -Dffmpeg_static=true \
     && ninja -C build && $sudo ninja -C build install); then
    echo "Building gpu-screen-recorder failed. End of the bundled FFmpeg build logs:"
    for log in "$dir"/gsr/build/extra/ffmpeg/*/build.log; do [ -f "$log" ] && { echo "== $log"; tail -n 25 "$log"; }; done
    rm -rf "$dir"
    return 1
  fi
  rm -rf "$dir"
}

# Brakujące zależności instalujemy menedżerem pakietów dystrybucji.
install_deps() {
  local sudo=""; [ "$(id -u)" -eq 0 ] || sudo="sudo"
  if command -v pacman >/dev/null; then
    # Arch nie wspiera częściowych aktualizacji, więc -Syu; w terminalu pacman pyta o zgodę
    local yes=""; [ -t 0 ] || yes="--noconfirm"
    $sudo pacman -Syu --needed $yes python-gobject gtk4 libadwaita mpv ffmpeg libpulse libnotify make gpu-screen-recorder
  elif command -v dnf >/dev/null; then
    $sudo dnf install -y python3-gobject gtk4 libadwaita mpv-libs ffmpeg-free pulseaudio-utils libnotify make
    { $sudo dnf install -y dnf-plugins-core && $sudo dnf copr enable -y brycensranch/gpu-screen-recorder-git \
      && $sudo dnf install -y gpu-screen-recorder; } || echo "Could not install gpu-screen-recorder from COPR."
  elif command -v apt-get >/dev/null; then
    $sudo apt-get update
    $sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 libmpv2 ffmpeg pulseaudio-utils libnotify-bin make
    if ! command -v gpu-screen-recorder >/dev/null; then
      $sudo apt-get install -y build-essential meson ninja-build pkg-config git cmake nasm python3 \
        libx11-dev libxcomposite-dev libxrandr-dev libxfixes-dev libxdamage-dev libwayland-dev libwayland-bin \
        wayland-protocols libva-dev libpulse-dev libdrm-dev libcap-dev libcap2-bin libdbus-1-dev libvulkan-dev \
        linux-libc-dev libpipewire-0.3-dev libspa-0.2-dev libgl-dev libegl-dev libglvnd-dev libmp3lame-dev
      build_gsr "$sudo"
    fi
  elif command -v zypper >/dev/null; then
    $sudo zypper install -y python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 libmpv2 ffmpeg pulseaudio-utils libnotify-tools make
    if ! command -v gpu-screen-recorder >/dev/null; then
      $sudo zypper install -y gcc gcc-c++ meson ninja pkgconf git cmake nasm python3 \
        libX11-devel libXcomposite-devel libXrandr-devel libXfixes-devel libXdamage-devel wayland-devel \
        wayland-protocols-devel libva-devel libpulse-devel libdrm-devel libcap-devel libcap-progs dbus-1-devel \
        vulkan-headers linux-glibc-devel pipewire-devel Mesa-libGL-devel Mesa-libEGL-devel libglvnd-devel libmp3lame-devel
      build_gsr "$sudo"
    fi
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
if systemctl --user show-environment >/dev/null 2>&1; then
  systemctl --user daemon-reload
  systemctl --user enable --now backtape.service
else
  # bez systemd (OpenRC, runit, s6): autostart XDG przy logowaniu i start od razu
  mkdir -p "$HOME/.config/autostart"
  printf '[Desktop Entry]\nType=Application\nName=Backtape recorder\nExec=%s daemon\nNoDisplay=true\n' \
    "$HOME/.local/bin/backtape" > "$HOME/.config/autostart/backtape-recorder.desktop"
  setsid "$HOME/.local/bin/backtape" daemon >/dev/null 2>&1 < /dev/null &
fi
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
echo "Installed. Backtape records in the background; Alt+F8 saves a clip. Open it from the app menu."
