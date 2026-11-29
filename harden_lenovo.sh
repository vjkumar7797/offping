#!/usr/bin/env bash
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0  (Copyright (c) 2026 vjkumar7797; see LICENSE)
# Harden the Lenovo server. Run on the Lenovo:  bash ~/offping/harden_lenovo.sh
# Safe to re-run. Every change is printed; see docs/SECURITY.md for what each one does.
set -euo pipefail

LAN="${LAN:-192.168.1.0/24}"
SSH_PORT="${SSH_PORT:-$(sudo sshd -T -C user=root,host=localhost,addr=127.0.0.1 2>/dev/null | awk '/^port /{print $2; exit}')}"
SSH_PORT="${SSH_PORT:-22}"   # keep whatever port sshd really listens on, so the firewall never locks you out
echo "    SSH port: $SSH_PORT (override with SSH_PORT=... to change it)"

echo "==> 1. SSH: keys only, no root, only user $USER, fewer login attempts"
if [ ! -s ~/.ssh/authorized_keys ]; then
  echo "    ~/.ssh/authorized_keys is empty: refusing to disable passwords (you'd be locked out)."; exit 1
fi
sudo tee /etc/ssh/sshd_config.d/20-hardening.conf >/dev/null <<EOF
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowUsers $USER
MaxAuthTries 3
LoginGraceTime 30
X11Forwarding no
AllowAgentForwarding no
EOF
if ! sudo sshd -t; then
  sudo rm -f /etc/ssh/sshd_config.d/20-hardening.conf; echo "    sshd config invalid: reverted, nothing changed"; exit 1
fi
echo "Port $SSH_PORT" | sudo tee /etc/ssh/sshd_config.d/10-port.conf >/dev/null
sudo systemctl reload sshd
sudo sshd -T -C user=$USER,host=localhost,addr=127.0.0.1 2>&1 | grep -E "^(passwordauthentication|permitrootlogin|allowusers|maxauthtries) " || echo "    (could not print effective sshd config; settings file is in place)"

echo "==> 2. Firewall: deny incoming by default; SSH and LocalSend only from the home LAN"
sudo ufw default deny incoming >/dev/null
sudo ufw default allow outgoing >/dev/null
for proto in tcp udp; do
  sudo ufw delete allow 53317/$proto >/dev/null 2>&1 || true   # Omarchy's LocalSend default: open to any network
done
sudo ufw allow from "$LAN" to any port 53317 proto tcp >/dev/null
sudo ufw allow from "$LAN" to any port 53317 proto udp >/dev/null
sudo ufw allow from "$LAN" to any port "$SSH_PORT" proto tcp >/dev/null
sudo ufw logging low >/dev/null
sudo ufw --force enable >/dev/null
sudo ufw status numbered || true

echo "==> 2b. Tailscale: accept no incoming tailnet connections (the bridge only connects out)"
command -v tailscale >/dev/null && sudo tailscale set --shields-up || echo "    tailscale not installed, skipped"

echo "==> 3. Bridge files: owner-only"
HERE="$(cd "$(dirname "$0")" && pwd)"
chmod 700 "$HERE"
chmod 600 "$HERE/.env" "$HERE/conversations.json" 2>/dev/null || true

echo "==> 4. Journal: keep bridge logs (which contain your questions) at most 2 weeks"
sudo mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nMaxRetentionSec=2week\n' | sudo tee /etc/systemd/journald.conf.d/retention.conf >/dev/null
sudo systemctl restart systemd-journald

echo
echo "Done. Ollama listens on 127.0.0.1 only and the disk is LUKS-encrypted (checked separately)."
