# Decisions

Newest at the bottom. Each entry: what was decided, the alternatives, and why.

### 2026-11-29: Use an Android phone + SIM as the SMS gateway
- **Rejected:** the fibre broadband's bundled landline number. It's voice-only (VoIP), with no SMS.
- **Rejected:** cloud SMS providers. Twilio's India route doesn't allow replies, and no free two-way Indian number was found.
- **Rejected:** SMSforall. It works, but its design needs internet on the gateway phone (Firebase) and a signup.
- **Chosen:** SMS Gateway for Android (capcom6). Open source (Apache-2.0), Local Server mode works with no cloud.

### 2026-11-29: Standard `app-release.apk`, not `app-insecure.apk`
The standard build was enough once the bridge switched to polling.

### 2026-11-29: Webhook over USB → polling over Wi-Fi
- The gateway rejects plain-HTTP webhooks except to `127.0.0.1`.
- v1 used `adb reverse tcp:8000 tcp:8000` over USB. It worked, but needed a cable.
- v2 polls `GET /inbox` every 5 s, so it works on any reachable network and needs no HTTPS.

### 2026-11-29: Require `ALLOWED_NUMBERS`
After a restart once failed silently and left an unrestricted bridge running, the bridge now refuses to start without an allowlist.

### 2026-11-29: Subscriptions through official CLIs, not API keys
`claude -p` (Claude plan) and `codex exec` (ChatGPT plan) use the user's existing subscriptions at no extra cost. Both need internet; `AI` (local) doesn't.

### 2026-11-29: Move the server from the Mac to a Lenovo laptop on Omarchy
- Hardware: i-series Skylake-U, 4 threads, 8 GB RAM, Intel HD 520 (CPU-only inference).
- Model: `qwen3:4b` at first (see below). The Mac's custom `qwen3.8-4b-distill` isn't in the Ollama library.
- Runs as a systemd user service with linger, so it survives reboots and logouts.

### 2026-11-29: Tailscale to link the server and gateway phone across networks
- **Rejected:** the app's Cloud mode, because a third party would see the messages.
- **Rejected:** an on-phone LLM. It works fully offline but only fits a much weaker model. Kept as a possible fallback.
- Tailscale's free plan gives each device a stable `100.x` address on any network. Requires internet on both ends.

### 2026-11-29: `qwen3:4b-instruct` on the Lenovo, kept loaded
- `qwen3:4b` (the library default) is a reasoning-only build. It ignores `think: false`, so replies began with "Hmm, the user is asking…" and took up to 98 s.
- `qwen3:4b-instruct` answers directly in about 8 s warm. `qwen3:1.7b` remains the fallback if this is too slow.
- `keep_alive: 24h` keeps about 2.5 GB of the 8 GB RAM in use, in exchange for no 30 s cold start per text.

### 2026-11-29: Tailscale without DNS takeover
`tailscale up --operator=$USER --accept-dns=false`: the bridge uses IPs, so MagicDNS isn't needed, and leaving DNS alone removes
the one way Tailscale could break normal internet. No exit node, no accepted routes. On Android, don't enable "Block connections without VPN".

### 2026-11-29: SSH on a non-standard port, LAN-only
The Lenovo's sshd listens on 2222, ufw allows it only from `192.168.1.0/24`, and login uses a key.

### 2026-11-29: Join the gateway phone to Tailscale without signing in on it
- The owner didn't want a personal email on the test phone.
- **Rejected:** a pre-auth key, because it would have had to be pasted into the phone.
- **Chosen:** start login on the phone, approve its one-time `login.tailscale.com/a/…` link from the Mac.

### 2026-11-29: Rename `CLAUDE` → `AIPRO`, Haiku 5.5 at medium effort
The owner's naming: `AI` = free local model, `AIPRO` = paid subscription. Haiku is the fastest and lightest on Pro
usage limits; medium effort balances speed and quality for 300-character answers. Both can be changed in `.env`.

### 2026-11-29: Our own conversation history instead of CLI sessions
- **Rejected:** `claude --resume <session>`. It only works for Claude, and it grows the session forever.
- **Chosen:** keep the last 6 exchanges per number+trigger in a JSON file and send them with each question.
  The same approach works for Ollama, Claude and Codex, caps cost per text, and resets after 30 min idle or on `<TRIGGER> new`.

### 2026-11-29: Force replies into GSM-7
One emoji or curly quote switches the whole SMS to UCS-2 (70 characters per part instead of 160). A reply seen
on 2026-11-29 with a 😏 likely went out as 5 SMS instead of 2. Replies are now mapped to GSM-7 before sending.

### 2026-11-29: Security hardening
- **SMS PIN, optional:** sender numbers can be spoofed, so the allowlist alone isn't proof. A PIN after the trigger is
  the only check the owner's phone can add without an app. Off until the owner picks one.
- **Two caps:** bridge (20/h per sender, 100/day) and gateway app (150 SMS/day), so a bug or a spoofer can't run up SMS or Pro usage.
- **Tailscale shields-up on the Lenovo + policy allowing only lenovo → gateway:8080.** Admin SSH stays LAN-only.
- **Rejected: the gateway's own message encryption.** It's designed for its cloud relay; on our path WireGuard already encrypts.
- **Rejected: turning off USB debugging now.** Kept on until setup is finished, because it's how the phone is managed from the Mac.

### 2026-11-29: Unattended boot (open)
Findings on the server (an old IdeaPad):
- **Battery:** is dead (0%, not charging). A power cut switches the laptop off instantly.
- **Auto power-on after a cut:** IdeaPad BIOSes may not offer an AC power-on option; this must be checked in the BIOS.
  Without it, no software can power the laptop on.
- **Disk unlock:** the disk is LUKS-encrypted, so even if it powers on, boot stops at the passphrase prompt. The TPM 2.0
  chip could unlock it automatically (`systemd-cryptenroll --tpm2-device=auto`), but then a stolen laptop boots to the
  login screen with the disk unlocked. That's a security trade-off for the owner to decide.

### 2026-11-29: Sleep when quiet, timer wake every 2 min
- **Rejected: Wake-on-LAN.** It needs the wired port and the same LAN. The server is on USB Wi-Fi, and the phone is often on mobile data.
- **Chosen: RTC timer wake.** Accepted up to ~2½ min for the first reply after a quiet spell, in exchange
  for ~2 W average instead of ~6–8 W.
- Tested before building: one 60 s deep-sleep cycle; everything back within 11 s of waking.
- It doesn't help with power cuts (dead battery); that's still open.

### 2026-11-29: No picture questions (MMS) for now
- Pictures can't travel by SMS; they need MMS. The gateway can receive MMS (`GET /inbox?type=MMS`, attachments
  endpoint), and `AIPRO` (Haiku 5.5) can read images, so the bridge side would be a small change.
- Tested: the owner's phone showed "Not sent". The phone's MMS store had nothing new since 2024, so nothing reached the gateway.
  Cause: the owner's mobile plan doesn't include MMS. Adding it costs money, which breaks the zero-budget rule.
- Revisit if the plan changes. Note that RCS must be off for the test phone's conversation, and the test phone needs mobile data on to download MMS.
