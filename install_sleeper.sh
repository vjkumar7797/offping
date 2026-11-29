#!/usr/bin/env bash
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0  (Copyright (c) 2026 vjkumar7797; see LICENSE)
# Install the sleep-when-quiet service. Run on the Lenovo:  bash ~/offping/install_sleeper.sh
# Undo:  bash ~/offping/install_sleeper.sh --undo
# Settings (edit /etc/systemd/system/offping-sleeper.service, then restart): IDLE_SECONDS, WAKE_EVERY, WAKE_GRACE
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

if [ "${1:-}" = "--undo" ]; then
  sudo systemctl disable --now offping-sleeper 2>/dev/null || true
  sudo rm -f /etc/systemd/system/offping-sleeper.service /etc/systemd/logind.conf.d/10-lid-ignore.conf
  sudo rm -rf /usr/local/lib/offping-sleeper
  sudo systemctl daemon-reload; sudo systemctl kill -s HUP systemd-logind
  echo "Sleeper removed; the laptop stays awake again."; exit 0
fi

echo "==> Root-owned copy of the sleeper (root never runs code from your writable home folder)"
sudo install -d -o root -g root -m 755 /usr/local/lib/offping-sleeper
sudo install -o root -g root -m 755 "$HERE/sleeper.py" /usr/local/lib/offping-sleeper/sleeper.py

echo "==> Lid close does nothing (a lid-triggered sleep would have no wake alarm)"
sudo mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nHandleLidSwitch=ignore\nHandleLidSwitchExternalPower=ignore\nHandleLidSwitchDocked=ignore\n' \
  | sudo tee /etc/systemd/logind.conf.d/10-lid-ignore.conf >/dev/null
sudo systemctl kill -s HUP systemd-logind

echo "==> Undo keep_awake_lenovo.sh if it was run (it blocks sleep)"
sudo rm -f /etc/systemd/logind.conf.d/10-server.conf
sudo systemctl unmask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target >/dev/null 2>&1 || true

echo "==> Service"
sudo tee /etc/systemd/system/offping-sleeper.service >/dev/null <<UNIT
[Unit]
Description=Sleep when no SMS traffic; wake on a timer to check for texts
After=network-online.target

[Service]
Environment=BRIDGE_DIR=$HERE
Environment=IDLE_SECONDS=300
Environment=WAKE_EVERY=120
Environment=WAKE_GRACE=60
ExecStart=/usr/bin/python3 -u /usr/local/lib/offping-sleeper/sleeper.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now offping-sleeper
sleep 2; systemctl is-active offping-sleeper; journalctl -u offping-sleeper -n 3 --no-pager -o cat
echo
echo "Installed. Stay awake temporarily: touch $HERE/.stay_awake  (remove it to resume sleeping)."
echo "While an SSH session is open, it also stays awake."
