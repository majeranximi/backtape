#!/usr/bin/env bash
# Usuwa instalację z install.sh. Klipy i ustawienia (~/.config/backtape) zostają.
cd "$(dirname "$0")"
"$HOME/.local/bin/backtape" quit >/dev/null 2>&1
systemctl --user disable --now backtape.service 2>/dev/null
rm -f "$HOME/.config/autostart/backtape-recorder.desktop"
make uninstall PREFIX="$HOME/.local" SYSTEMD_USER_DIR="$HOME/.config/systemd/user" >/dev/null
rm -rf "$HOME/.cache/backtape"
systemctl --user daemon-reload 2>/dev/null
echo "Removed. Your clips and settings (~/.config/backtape) were kept."
