#!/usr/bin/env bash
# Usuwa instalację z install.sh. Klipy i ustawienia (~/.config/backtape) zostają.
cd "$(dirname "$0")"
systemctl --user disable --now backtape.service 2>/dev/null
make uninstall PREFIX="$HOME/.local" SYSTEMD_USER_DIR="$HOME/.config/systemd/user" >/dev/null
rm -rf "$HOME/.cache/backtape"
systemctl --user daemon-reload
echo "Removed. Your clips and settings (~/.config/backtape) were kept."
