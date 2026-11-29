#!/usr/bin/env bash
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0  (Copyright (c) 2026 vjkumar7797; see LICENSE)
# Set up OffPing (AI by SMS) on an Omarchy (Arch Linux) laptop.
# Run from inside the offping folder:  bash setup_omarchy.sh
set -euo pipefail

MODEL="${OLLAMA_MODEL:-qwen3:4b-instruct}"
HERE="$(cd "$(dirname "$0")" && pwd)"

echo "==> Installing python, ollama, tailscale (pacman)"
sudo pacman -S --needed --noconfirm python ollama tailscale

echo "==> Starting Ollama and Tailscale services"
sudo systemctl enable --now ollama tailscaled

echo "==> Pulling model $MODEL (one-time download)"
ollama pull "$MODEL"

if [ ! -f "$HERE/.env" ]; then
  cat > "$HERE/.env" <<EOF
export GATEWAY_URL=http://PHONE_ADDRESS:8080
export GATEWAY_USER=sms
export GATEWAY_PASS=CHANGE_ME
export ALLOWED_NUMBERS=+91XXXXXXXXXX
export OLLAMA_MODEL=$MODEL
EOF
  chmod 600 "$HERE/.env"
  echo "==> Created $HERE/.env — fill in the phone address, password and your number."
fi

echo "==> Installing bridge as a user service (starts on login, restarts on failure)"
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/offping.service <<EOF
[Unit]
Description=OffPing: AI by SMS (bridge)
After=network-online.target

[Service]
WorkingDirectory=$HERE
Environment=PATH=%h/.local/share/mise/shims:%h/.local/bin:/usr/local/bin:/usr/bin
ExecStart=/bin/bash -c '. ./.env && exec python3 -u bridge.py'
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable offping
# keep the service running after logout / without a login session
sudo loginctl enable-linger "$USER"

echo
echo "Done. Next:"
echo "  1. sudo tailscale up --operator=\$USER --accept-dns=false   (sign in; then the Tailscale app on the gateway phone)"
echo "  2. edit .env with the phone's Tailscale address (100.x.x.x) and gateway password"
echo "  3. systemctl --user restart offping && journalctl --user -u offping -f"
