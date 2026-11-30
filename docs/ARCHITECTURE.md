# Architecture

## Components

| Piece | What it is | Runs on |
|---|---|---|
| Sending phone | Any phone with SMS. Mobile data and Wi-Fi can be off. | Anywhere with signal |
| Gateway phone | Android phone + SIM running **SMS Gateway for Android** (capcom6, Apache-2.0) in Local Server mode. Exposes a REST API on port 8080 with HTTP basic auth. | Anywhere with mobile signal |
| Server | `bridge.py` (Python standard library only) + Ollama + optional `claude` / `codex` CLIs | Lenovo laptop, Omarchy Linux (was a Mac during prototyping) |
| Link | Same Wi-Fi, or **Tailscale** when the phone and server are on different networks | — |

## Message flow

1. You text `AI why is the sky blue?` to the gateway SIM's number.
2. The gateway app stores it in the phone's SMS inbox.
3. `bridge.py` polls `GET /inbox?type=SMS&from=<start time>` every 5 s.
4. New message from an allowed number with a trigger word goes to the matching backend:
   - `AI` → Ollama `POST /api/chat` with `think: false`, max 200 tokens
   - `AIPRO` → `claude -p --model claude-haiku-5-5 --effort medium --tools ""` (prompt on stdin)
   - `GPT` → `codex exec --ephemeral -s read-only -o <file> -` (question on stdin)
5. The answer is mapped to GSM-7 (curly quotes → straight, dashes → `-`, accents stripped, emoji dropped),
   collapsed to one line and cut to `MAX_REPLY_CHARS` (300). A GSM-7 SMS holds 160 characters (153 per part
   when split); any other character forces UCS-2: 70 (67 per part).
6. `POST /messages` on the gateway sends the reply by SMS.

## Why polling instead of webhooks

The gateway's webhook API only accepts `https://` URLs, or `http://127.0.0.1`. The first prototype used a
webhook to `127.0.0.1` tunnelled to the Mac with `adb reverse` over USB. That tied the phone to a cable,
so the bridge was switched to polling `/inbox`, which works over plain HTTP on any network the server can reach.

## Safety

- `ALLOWED_NUMBERS` is required: the bridge refuses to start without it, so strangers can't spend your SMS or subscription usage.
- Seen-message IDs and a start-time filter stop old texts from being answered again after a restart.
- Codex runs read-only and Claude runs with no tools, so a text can't make them change files.
- `.env` (gateway password) is git-ignored and `chmod 600`.
- The gateway app shows a public IPv6 address. Keep the router's IPv6 firewall on, or rely on Tailscale only.

## Gateway API endpoints used

`GET /inbox`, `POST /messages`, `GET /messages`, `GET /health`. The full list is at `http://<phone>:8080/docs/`.

## Conversation memory

- Key: `<sender number>|<trigger>`, so `AI` and `AIPRO` conversations are separate.
- Stored in `conversations.json` next to `bridge.py` (git-ignored, `chmod 600`), so it survives restarts.
- Keeps the last `CONTEXT_TURNS` (6) question/answer pairs; forgotten after `CONTEXT_IDLE_MINUTES` (30) of silence.
- `AI new` / `AIPRO reset` / `GPT clear` wipes that conversation and replies with a confirmation.
- Ollama gets the history as chat messages. The CLIs get a plain-text transcript ("User: … / You: …"), because each
  `claude -p` / `codex exec` call is a fresh session.

## Power: sleep when quiet

`sleeper.py` runs as root (`offping-sleeper.service`, from a root-owned copy in `/usr/local/lib/offping-sleeper/`, so root never
runs code from the user-writable folder). It talks to the bridge through files in the bridge folder:

| File | Written by | Meaning |
|---|---|---|
| `.last_poll` | bridge, after each successful inbox check | Inbox has been checked since waking |
| `.last_activity` | bridge, after answering | Conversation is active; stay up `IDLE_SECONDS` (300) |
| `.busy` | bridge, while answering | Never sleep mid-answer |
| `.stay_awake` | owner, by hand | Manual override |

When none of these apply and no SSH session is open, it runs `rtcwake -m mem -s 120`: deep sleep (S3) with an RTC
alarm. After waking it waits up to `WAKE_GRACE` (60 s) for the bridge's first inbox check, so texts that arrived during
sleep are seen. Texts are never lost: they wait in the phone's inbox. The lid switch is set to `ignore`, because a
lid-triggered sleep would have no wake alarm.

## Gateway fallback

`GATEWAY_URL` (the phone's Tailscale address) is the primary. If `GATEWAY_FALLBACK_URL` is set (the phone's home
Wi-Fi address), connection failures on the primary switch the bridge to the fallback (logged as
`gateway: now using fallback ...`), and it tries the primary again every 60 s. HTTP errors such as 401 come from the
phone itself, so they never trigger the fallback. With both devices at home this keeps working even without Tailscale.

## Long answers and the offline fallback

- **Parts:** answers can be up to `ANSWER_MAX_CHARS` (900). They're split on sentence or word boundaries into replies of
  at most `MAX_REPLY_CHARS` (300), labelled `(1/3, text MORE)`. Only the first is sent; texting `MORE` (or `AI more`)
  sends the next, which saves SMS when the first part is enough.
- **Offline fallback:** answered questions are stored in `answer_cache.json` (600, git-ignored, last 500). If the
  model fails, the bridge replies with the closest earlier answer (Jaccard similarity of question words, at least 0.5),
  prefixed `(offline answer)`.
