# Security

Goal: only your phone gets answers, and nobody else can read, send or spend anything through the setup.

## Threats and controls

| Threat | Control | Where |
|---|---|---|
| A stranger texts the gateway number | `ALLOWED_NUMBERS`: other senders are ignored and never get a reply. Required, or the bridge won't start. | bridge |
| Someone **spoofs** your number as the SMS sender (possible through some SMS gateways) | `SMS_PIN` (optional): the word after the trigger must be your PIN (`AI 4821 question`). A wrong or missing PIN is ignored silently. Compared in constant time. | bridge |
| A spoofer or a bug burns SMS or subscription usage | 20 answers per sender per hour and 100 per day (`RATE_PER_HOUR`, `RATE_PER_DAY`), plus a daily sending cap inside the gateway app (see below) | bridge + gateway |
| Someone on the Wi-Fi or the internet uses the gateway API to send SMS | A **long random** gateway password. The bridge reaches the API only over Tailscale (WireGuard-encrypted). | gateway |
| Another device on the tailnet reaches the phone or the server | Tailscale policy: only `server → gateway:8080` allowed ([tailscale-policy.hujson](../tailscale-policy.hujson)); the server runs `tailscale set --shields-up`, so it accepts no incoming tailnet connections | Tailscale |
| SSH brute force or a stolen password | Key-only SSH, no root login, `AllowUsers <you>`, 3 tries, LAN-only firewall rule | server |
| Other open ports on the server | ufw default deny incoming; LocalSend (Omarchy default, 53317) limited to the LAN; Ollama bound to 127.0.0.1 | server |
| Server stolen | Full-disk encryption (LUKS) | server |
| Someone at the server's keyboard | Disable desktop auto-login. The bridge, sleeper, Ollama and Tailscale run without anyone logged in (systemd linger). | server |
| Your questions sitting in logs | Journal kept 2 weeks; gateway logs 7 days; `.env` and `conversations.json` are `600`, the folder `700`; none of them in git | server + gateway |
| A text tricks AIPRO/GPT into acting on the server | Claude runs with `--tools ""` (no tools); Codex runs `-s read-only` in a temp dir. Replies only ever go to the sender, who is already allowed. | bridge |
| Root code tampered with | The root-run sleeper runs from a root-owned copy in `/usr/local/lib/offping-sleeper/`, never from the user-writable folder | server |
| Gateway phone stolen or plugged into a stranger's computer | Screen lock, SIM PIN lock, USB debugging and developer options off once setup is done | phone |
| Apps killed in the background | Exempt SMS Gateway and Tailscale from battery optimisation | phone |

## Checklist

1. Server: `bash ~/offping/harden_lenovo.sh`. It keeps sshd on its current port (or `SSH_PORT=...`) and allows that port from the LAN only.
2. Gateway app → Settings → Local server: set a **long random password** (16+ characters), then put it in `GATEWAY_PASS` in `.env`.
3. Gateway sending cap and log retention, through the gateway API:
   ```bash
   curl -X PATCH -u "$GATEWAY_USER:$GATEWAY_PASS" -H 'Content-Type: application/json' "$GATEWAY_URL/settings" \
     -d '{"messages":{"limit_period":"PerDay","limit_value":150,"log_lifetime_days":7},"logs":{"lifetime_days":7}}'
   ```
4. Tailscale admin → Access controls: paste `tailscale-policy.hujson` with your own addresses. Remove devices you no longer use.
5. Optional SMS PIN: `echo 'export SMS_PIN=<4-8 digits>' >> ~/offping/.env && systemctl --user restart offping`
6. Server: disable desktop auto-login (on Omarchy: `sudo mv /etc/sddm.conf.d/autologin.conf{,.disabled}`, then log out).
7. Phone: SIM card lock on. When setup is finished, turn off **USB debugging** and **Developer options**.

## Notes

- The gateway's local API is plain HTTP. Over Tailscale it's encrypted by WireGuard; on the LAN it isn't, so point the bridge at the Tailscale address.
- On mobile data the phone may get a public IPv6 address, and Android can't firewall it without root. Use a long random gateway password; it's the main protection there.
- Tailscale node keys expire after 180 days by default. Leaving expiry on is safer (re-approve twice a year); turning it off is more convenient.
- **Fallback over home Wi-Fi is unencrypted:** the gateway API is plain HTTP, so on the fallback path the gateway
  password and message text cross the home Wi-Fi in the clear. Leave `GATEWAY_FALLBACK_URL` unset if others share your Wi-Fi.
