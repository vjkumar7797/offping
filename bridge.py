#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 vjkumar7797. Free for non-commercial use; see LICENSE.
"""OffPing: AI by SMS, no internet needed on your phone. SMS <-> LLM bridge for SMS Gateway for Android (Local Server mode).

The server polls the phone's GET /inbox every few seconds, answers new texts
that start with a trigger word, and replies through POST /messages.

  AI <question>      -> local Ollama model (no internet needed on the server)
  AIPRO <question>   -> Claude subscription via the `claude` CLI (Haiku 5.5, medium effort)
  GPT <question>     -> ChatGPT plan via the `codex` CLI
  <TRIGGER> new      -> forget that conversation and start fresh

Each (phone number, trigger) pair keeps its own short conversation, so
follow-up questions work. It resets after CONTEXT_IDLE_MINUTES of silence.

Replies are cleaned to the GSM-7 SMS alphabet (no emoji or curly quotes), so
each SMS part holds 160 characters instead of 70.

Standard library only. Configure with environment variables (see docs/SETUP.md).
"""
import base64
import hmac
import json
import os
import subprocess
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone

GATEWAY_URL = os.environ.get("GATEWAY_URL", "").rstrip("/")  # required, e.g. http://100.x.y.z:8080
GATEWAY_USER = os.environ.get("GATEWAY_USER", "sms")
GATEWAY_PASS = os.environ.get("GATEWAY_PASS", "")
ALLOWED = {n.strip() for n in os.environ.get("ALLOWED_NUMBERS", "").split(",") if n.strip()}
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:4b-instruct")
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "claude")
AIPRO_MODEL = os.environ.get("AIPRO_MODEL", "claude-haiku-5-5")
AIPRO_EFFORT = os.environ.get("AIPRO_EFFORT", "medium")
CODEX_BIN = os.environ.get("CODEX_BIN", "codex")
CODEX_MODEL = os.environ.get("CODEX_MODEL", "")
MAX_CHARS = int(os.environ.get("MAX_REPLY_CHARS", "300"))
POLL_SECONDS = float(os.environ.get("POLL_SECONDS", "5"))
CONTEXT_TURNS = int(os.environ.get("CONTEXT_TURNS", "6"))
CONTEXT_IDLE_MINUTES = float(os.environ.get("CONTEXT_IDLE_MINUTES", "30"))
STATE_FILE = os.environ.get("STATE_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                       "conversations.json"))
# Security: SMS sender numbers can be spoofed, so an optional PIN proves the text is really yours.
SMS_PIN = os.environ.get("SMS_PIN", "").strip()
RATE_PER_HOUR = int(os.environ.get("RATE_PER_HOUR", "20"))   # answered texts per sender per hour
RATE_PER_DAY = int(os.environ.get("RATE_PER_DAY", "100"))    # answered texts in total per day

SYSTEM = (
    "You answer questions sent by SMS. Reply in plain text, no markdown, no emoji, "
    f"in at most {MAX_CHARS} characters. Be direct. Use the earlier messages in the "
    "conversation for context when the question refers to them."
)

# ---------------------------------------------------------------- SMS text cleanup

GSM7 = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
    "^{}\\[~]|€"
)
REPLACE = {
    "‘": "'", "’": "'", "‚": "'", "′": "'", "“": '"', "”": '"', "„": '"', "″": '"',
    "–": "-", "—": "-", "‐": "-", "‑": "-", "−": "-", "…": "...", "•": "-", "·": "-",
    " ": " ", " ": " ", " ": " ", "×": "x", "÷": "/", "→": "->", "←": "<-",
    "≈": "~", "≤": "<=", "≥": ">=", "°": " deg", "©": "(c)", "®": "(R)", "™": "TM",
}


def gsm_clean(text):
    """Map text onto the GSM-7 alphabet: fix quotes/dashes, strip accents and emoji."""
    out = []
    for ch in text:
        if ch in GSM7:
            out.append(ch)
        elif ch in REPLACE:
            out.append(REPLACE[ch])
        else:  # e.g. "ï" -> "i"; emoji and other symbols are dropped
            out.append("".join(c for c in unicodedata.normalize("NFKD", ch) if c in GSM7))
    return " ".join("".join(out).split())


def shorten(text):
    text = gsm_clean(text)
    return text if len(text) <= MAX_CHARS else text[: MAX_CHARS - 3].rstrip() + "..."

# ---------------------------------------------------------------- conversation memory


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # never world-readable
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)


def get_history(state, key):
    conv = state.get(key)
    if not conv or time.time() - conv["updated"] > CONTEXT_IDLE_MINUTES * 60:
        return []
    return conv["turns"]


def add_turn(state, key, question, answer):
    turns = get_history(state, key) + [[question, answer]]
    state[key] = {"updated": time.time(), "turns": turns[-CONTEXT_TURNS:]}
    save_state(state)


def transcript(history, question):
    """Plain-text prompt for CLI backends that take a single message."""
    lines = []
    if history:
        lines.append("Earlier in this SMS conversation:")
        for q, a in history:
            lines += [f"User: {q}", f"You: {a}"]
        lines.append("")
    lines.append(f"User: {question}")
    return "\n".join(lines)

# ---------------------------------------------------------------- backends


def _http(method, url, body=None, headers=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def ask_ollama(question, history=()):
    messages = [{"role": "system", "content": SYSTEM}]
    for q, a in history:
        messages += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
    messages.append({"role": "user", "content": question})
    res = _http("POST", f"{OLLAMA_URL}/api/chat", {
        "model": OLLAMA_MODEL, "stream": False, "think": False, "messages": messages,
        "options": {"num_predict": 200},
        "keep_alive": os.environ.get("OLLAMA_KEEP_ALIVE", "24h"),  # avoid ~30 s cold loads
    })
    return res["message"]["content"]


def ask_aipro(question, history=()):
    """Claude subscription via Claude Code, no tools, fixed model and effort."""
    cmd = [CLAUDE_BIN, "-p", "--model", AIPRO_MODEL, "--effort", AIPRO_EFFORT,
           "--append-system-prompt", SYSTEM, "--tools", ""]
    out = subprocess.run(cmd, input=transcript(history, question), capture_output=True,
                         text=True, timeout=180, cwd=os.path.expanduser("~"))
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or out.stdout.strip())
    return out.stdout


def ask_gpt(question, history=()):
    """ChatGPT plan via the Codex CLI (sign in once with `codex login`)."""
    with tempfile.NamedTemporaryFile("r", suffix=".txt") as f:
        cmd = [CODEX_BIN, "exec", "--skip-git-repo-check", "--ephemeral",
               "-s", "read-only", "--color", "never", "-o", f.name]
        if CODEX_MODEL:
            cmd += ["-m", CODEX_MODEL]
        out = subprocess.run(cmd + ["-"], input=f"{SYSTEM}\n\n{transcript(history, question)}",
                             capture_output=True, text=True, timeout=240,
                             cwd=tempfile.gettempdir())
        with open(f.name) as out_file:  # re-open: codex may replace the file
            answer = out_file.read().strip()
    if out.returncode != 0 or not answer:
        raise RuntimeError(out.stderr.strip()[-300:] or "no answer")
    return answer


BACKENDS = {"ai": ask_ollama, "aipro": ask_aipro, "gpt": ask_gpt}
RESET_WORDS = {"new", "reset", "clear"}


def route(text, pin=None):
    """Return (trigger, question) for "<TRIGGER> [PIN] <question>", else (None, None).

    When a PIN is configured, the word after the trigger must match it exactly;
    otherwise the text is ignored without any reply.
    """
    pin = SMS_PIN if pin is None else pin
    word, _, rest = text.strip().partition(" ")
    trigger = word.lower().rstrip(":,")
    if trigger not in BACKENDS:
        return None, None
    if pin:
        given, _, rest = rest.strip().partition(" ")
        if not hmac.compare_digest(given.encode(), pin.encode()):
            return None, None
    question = rest.strip()
    return (trigger, question) if question else (None, None)


class RateLimiter:
    """Caps answered texts per sender per hour and in total per day (protects SMS + subscription use)."""

    def __init__(self, per_hour, per_day):
        self.per_hour, self.per_day, self.hits = per_hour, per_day, {}

    def allow(self, sender, now=None):
        now = time.time() if now is None else now
        recent = [t for t in self.hits.get(sender, []) if now - t < 3600]
        day = [t for ts in self.hits.values() for t in ts if now - t < 86400]
        if len(recent) >= self.per_hour or len(day) >= self.per_day:
            return False
        self.hits[sender] = [t for t in self.hits.get(sender, []) if now - t < 86400] + [now]
        return True

# ---------------------------------------------------------------- gateway


def _auth_header():
    tok = base64.b64encode(f"{GATEWAY_USER}:{GATEWAY_PASS}".encode()).decode()
    return {"Authorization": f"Basic {tok}"}


def send_sms(number, text):
    return _http("POST", f"{GATEWAY_URL}/messages",
                 {"textMessage": {"text": text}, "phoneNumbers": [number]},
                 headers=_auth_header(), timeout=30)


HERE = os.path.dirname(os.path.abspath(__file__))
MARK_DIR = os.environ.get("MARK_DIR", HERE)  # where sleeper.py looks for signal files


def mark(name):
    """Signal files for sleeper.py: .last_poll, .last_activity, .busy."""
    path = os.path.join(MARK_DIR, name)
    with open(path, "a"):
        os.utime(path)


def fetch_inbox(since_iso):
    q = urllib.parse.urlencode({"type": "SMS", "limit": 50, "from": since_iso})
    return _http("GET", f"{GATEWAY_URL}/inbox?{q}", headers=_auth_header(), timeout=20)


def handle(msg, state, limiter):
    number = msg.get("sender", "")
    if number not in ALLOWED:
        print(f"ignored sender {number}", flush=True)
        return
    trigger, question = route(msg.get("contentPreview", ""))
    if not trigger:
        return
    if not limiter.allow(number):
        print(f"rate limit hit for {number}; not answering", flush=True)
        return
    mark(".busy")  # keeps the server awake while answering
    try:
        _answer(number, trigger, question, state)
    finally:
        mark(".last_activity")
        try:
            os.remove(os.path.join(MARK_DIR, ".busy"))
        except OSError:
            pass


def _answer(number, trigger, question, state):
    key = f"{number}|{trigger}"
    if question.lower().rstrip(".!") in RESET_WORDS:
        state.pop(key, None)
        save_state(state)
        answer = f"OK, new {trigger.upper()} conversation started."
    else:
        history = get_history(state, key)
        print(f"<- {number} [{trigger}, {len(history)} earlier]: {question}", flush=True)
        try:
            answer = shorten(BACKENDS[trigger](question, history))
            add_turn(state, key, question, answer)
        except Exception as e:
            answer = "Sorry, the model failed to answer."
            print(f"model error: {e}", flush=True)
    print(f"-> {number}: {answer}", flush=True)
    try:
        send_sms(number, answer)
    except Exception as e:
        print(f"send error: {e}", flush=True)


def main():
    if not ALLOWED:
        raise SystemExit("Set ALLOWED_NUMBERS so strangers can't use your SIM.")
    if not GATEWAY_URL:
        raise SystemExit("Set GATEWAY_URL to the gateway phone, e.g. http://100.x.y.z:8080")
    since = datetime.now(timezone.utc).isoformat(timespec="seconds")
    seen, state = {}, load_state()   # message id -> createdAt
    limiter = RateLimiter(RATE_PER_HOUR, RATE_PER_DAY)
    print(f"polling {GATEWAY_URL} every {POLL_SECONDS}s; allowed={sorted(ALLOWED)}; "
          f"triggers={sorted(BACKENDS)}; pin={'on' if SMS_PIN else 'off'}; "
          f"limits={RATE_PER_HOUR}/h per sender, {RATE_PER_DAY}/day", flush=True)
    while True:
        try:
            msgs = fetch_inbox(since)
            for m in sorted(msgs, key=lambda m: m.get("createdAt", "")):
                if m["id"] not in seen:
                    seen[m["id"]] = m.get("createdAt", "")
                    handle(m, state, limiter)
            # Move the window forward so the inbox query never fills up with old texts.
            # Keep same-timestamp ids in `seen` so the overlap isn't answered twice.
            if msgs:
                newest = max(m.get("createdAt", "") for m in msgs)
                if newest:
                    since = newest
                    seen = {i: t for i, t in seen.items() if t >= newest}
            mark(".last_poll")
        except Exception as e:
            print(f"poll error: {e}", flush=True)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
