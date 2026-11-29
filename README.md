# Backtape – Linux game clipper

<img src="data/backtape.svg" width="96" align="right" alt="">

Backtape is a clipper for Linux gamers. It keeps the last minutes of your game in memory and saves them as a clip when you press **Alt+F8**: instant replay like Medal or NVIDIA ShadowPlay, but for Linux, on Wayland and X11. Clips open in a small editor where you trim them and mute or rebalance each audio track before saving.

![Editor](docs/editor.png)

## What it does

- **Replay buffer.** Records in the background on the GPU (NVENC, VAAPI) through [gpu-screen-recorder](https://git.dec05eba.com/gpu-screen-recorder). The buffer length is configurable from 30 s to 10 min, 3 min by default.
- **Global hotkey.** Read straight from the keyboard, so it works in fullscreen games on Wayland and X11.
- **Separate audio tracks.**
  - The game itself, detected automatically for Steam, Proton and Wine games.
  - Discord, the browser, everything else, and the microphone.
  - You choose which app goes to which track.
- **Gallery** grouped by day, with search, rename and delete with undo.
- **Editor.**
  - Frame-accurate trimming on a zoomable timeline.
  - Per-track mute and volume, heard live in the preview.
  - Export to a single mixed track for sharing, or keep the tracks separate for video editors.
  - Optional downscale to 1080p or 720p on export.
- **English and Polish** interface.

| Gallery | Settings |
|---|---|
| ![Gallery](docs/gallery.png) | ![Settings](docs/settings.png) |

## Install

Backtape needs `gpu-screen-recorder`, GTK 4 with libadwaita (1.5 or newer), PyGObject, libmpv, ffmpeg, `pactl` and `notify-send`.

For the hotkey, your user must be in the `input` group. After running the command below, log out and back in:

```sh
sudo usermod -aG input $USER
```

Packages for each release are on the [Releases](https://github.com/majeranximi/backtape/releases) page.

### Arch Linux, CachyOS, Manjaro

```sh
git clone https://github.com/majeranximi/backtape && cd backtape/packaging/arch
makepkg -si
```

`gpu-screen-recorder` comes from the official `extra` repository.

### Fedora

```sh
sudo dnf copr enable brycensranch/gpu-screen-recorder-git
sudo dnf install ./backtape-*.noarch.rpm
```

For H.264 exports, use the `ffmpeg` from RPM Fusion instead of `ffmpeg-free`.

### Debian 13, Ubuntu 24.04 and newer, Linux Mint, Pop!_OS

```sh
sudo apt install ./backtape_*_all.deb
```

`gpu-screen-recorder` is not packaged by Debian or Ubuntu. `./install.sh --deps-only` from this repository builds and installs it for you (a few minutes), or follow [its README](https://git.dec05eba.com/gpu-screen-recorder/about/).

### Gentoo

Backtape comes as a small overlay; `gpu-screen-recorder` comes from GURU. As root:

```sh
emerge -an app-eselect/eselect-repository dev-vcs/git
eselect repository enable guru && emaint sync -r guru
eselect repository create backtape
git clone https://github.com/majeranximi/backtape /tmp/backtape
cp -r /tmp/backtape/packaging/gentoo/media-video /var/db/repos/backtape/
ebuild /var/db/repos/backtape/media-video/backtape/backtape-*.ebuild manifest
printf 'media-video/backtape ~amd64\nmedia-video/gpu-screen-recorder ~amd64\n' >> /etc/portage/package.accept_keywords/backtape
emerge -av media-video/backtape
```

Run `ebuild` on the copy in `/var/db/repos/backtape`, not on a loose file: outside an overlay it fails with "does not seem to have a valid PORTDIR structure".

### Any other distribution

On Arch, Fedora, Debian, Ubuntu, openSUSE and their derivatives, `install.sh` installs the missing dependencies with your package manager (asking for your password) and builds `gpu-screen-recorder` from source where the distribution does not package it. Elsewhere, install the dependencies yourself first.

```sh
git clone https://github.com/majeranximi/backtape && cd backtape
./install.sh
```

This installs into `~/.local`, enables the background service and adds Backtape to the app menu. `./uninstall.sh` removes it; your clips and settings are kept.

System-wide installs can use `make install PREFIX=/usr`.

## Using it

1. Open **Backtape** from the app menu. When it is installed from a package, turn on **Settings → General → Start on login** once, so the recorder runs in the background. With systemd this enables a user service; without it (OpenRC, runit, s6) it adds an XDG autostart entry that your desktop starts at login.
2. Play. Press **Alt+F8** to save the last minutes. A shutter sound and a notification confirm the save.
3. Click a clip in the gallery to trim it, mute tracks you don't want, and press **Save clip**.

Command line:

| Command | What it does |
|---|---|
| `backtape` | Opens the app |
| `backtape save` | Saves a clip, same as the hotkey |
| `backtape status` | Shows the recorder state |
| `systemctl --user restart backtape` | Restarts the recorder |

Clips go to `~/Videos/Backtape` by default. Settings are stored in `~/.config/backtape`, and the recorder log in `~/.local/state/backtape`.

## Development

```sh
python3 -m backtape        # run from the source tree
make test                  # translation checks
```

The editor preview uses libmpv through its render API, and the recorder runs as a separate user service (`backtape daemon`) that drives gpu-screen-recorder over its IPC socket.

## License

GPL-3.0-only. See [LICENSE](LICENSE).
