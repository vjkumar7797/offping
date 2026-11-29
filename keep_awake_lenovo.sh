#!/usr/bin/env bash
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0  (Copyright (c) 2026 vjkumar7797; see LICENSE)
# Keep the Lenovo server running 24/7: never suspend or hibernate, ignore the lid.
# Run on the Lenovo:  bash ~/offping/keep_awake_lenovo.sh     Undo: bash ~/offping/keep_awake_lenovo.sh --undo
# The screen may still turn off; that's fine and saves power. Only sleep is disabled.
set -euo pipefail

if [ "${1:-}" = "--undo" ]; then
  sudo rm -f /etc/systemd/logind.conf.d/10-server.conf
  sudo systemctl unmask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target
  sudo systemctl kill -s HUP systemd-logind
  echo "Sleep re-enabled."; exit 0
fi

echo "==> Lid close, power/suspend keys and idle: do nothing"
sudo mkdir -p /etc/systemd/logind.conf.d
sudo tee /etc/systemd/logind.conf.d/10-server.conf >/dev/null <<'EOF'
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
IdleAction=ignore
EOF
# HUP makes logind re-read its config without ending your session
sudo systemctl kill -s HUP systemd-logind

echo "==> Make suspend/hibernate impossible, whatever asks for it"
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target

echo "==> Check"
systemctl is-enabled suspend.target || true
grep -h Lid /etc/systemd/logind.conf.d/10-server.conf
echo "Done. You can close the lid; the bridge keeps running."
