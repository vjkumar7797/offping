# Changelog

## 1.1.0 (2026-11-30)

- **Gateway fallback:** `GATEWAY_FALLBACK_URL` lets the bridge reach the phone over home Wi-Fi when Tailscale is down.
- **Long answers:** up to 900 characters, sent as numbered 300-character parts; text `MORE` for the next part.
- **Offline fallback:** when the model fails, the closest earlier answer is sent, marked `(offline answer)`.
- Tests for all three.

## 1.0.0 (2026-11-29): first public release

- **Bridge** (`bridge.py`, Python standard library only): polls the SMS Gateway for Android inbox and replies by SMS.
  - Trigger words: `AI` (local Ollama), `AIPRO` (Claude Code CLI, Haiku 5.5 at medium effort), `GPT` (Codex CLI,
    **experimental**: not yet tested end to end).
  - Per-sender conversation memory (last 6 exchanges, 30 min idle reset, `<TRIGGER> new`).
  - Replies mapped to GSM-7 and trimmed to 300 characters.
  - Allowlist (required), optional SMS PIN, rate limits.
  - Inbox window moves forward as texts are handled, so a busy inbox never hides new texts.
- **Sleep when quiet** (`sleeper.py`, `install_sleeper.sh`): deep sleep after 5 min idle, RTC wake every 2 min.
- **Server scripts:** `setup_omarchy.sh` (Ollama, Tailscale, systemd user service), `harden_lenovo.sh` (SSH, firewall,
  shields-up, permissions, log retention), `keep_awake_lenovo.sh` (alternative to sleeping), `sleep_test.sh`.
- **Tailscale policy** allowing only server → gateway:8080.
- **Docs:** setup, architecture, decisions, security; blog post.

### Measured on an old 4-thread laptop (CPU only)
- Local `qwen3:4b-instruct`: ~8 s per answer once loaded. Claude Haiku via Claude Code: ~6 s.
- One sleep cycle: woke itself after 62 s; Wi-Fi back in 8 s, everything else in 11 s.
- A text sent while the server slept was answered and delivered 36 s after it reached the phone.

### Site
- Website is a single landing page (`index.html`, `landing.css`, `landing.js`) built to Google Chrome's
  modern-web-guidance: light/dark mode, animated SMS demo with Replay (static under reduced motion), FAQ accordion.
  The build story stays in the repo as [blog/offping.md](../blog/offping.md).

### Known limitations
- Pictures need MMS. The code doesn't support them yet.
- After a power cut, the server needs a BIOS "power on with AC" option and, with full-disk encryption, someone to enter the passphrase.
