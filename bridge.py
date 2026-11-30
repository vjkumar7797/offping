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
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

GATEWAY_URL = os.environ.get("GATEWAY_URL", "").rstrip("/")  # required, e.g. http://100.x.y.z:8080
# Optional second address for the same phone, e.g. its home Wi-Fi IP. Used only when GATEWAY_URL can't be reached.
GATEWAY_FALLBACK_URL = os.environ.get("GATEWAY_FALLBACK_URL", "").rstrip("/")
PRIMARY_RETRY_SECONDS = 60  # while on the fallback, try the primary again this often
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
MAX_CHARS = int(os.environ.get("MAX_REPLY_CHARS", "300"))        # per SMS reply (2 GSM-7 segments)
ANSWER_MAX_CHARS = int(os.environ.get("ANSWER_MAX_CHARS", "900"))  # whole answer; split into parts, rest on MORE
CACHE_FILE = os.environ.get("CACHE_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                       "answer_cache.json"))
CACHE_SIZE = int(os.environ.get("CACHE_SIZE", "500"))            # past answers kept for the offline fallback
CACHE_MIN_SIMILARITY = float(os.environ.get("CACHE_MIN_SIMILARITY", "0.5"))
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
    f"in at most {ANSWER_MAX_CHARS} characters, most important point first. Be direct. Use the earlier messages in the "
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


def shorten(text, limit=None):
    limit = limit or ANSWER_MAX_CHARS
    text = gsm_clean(text)
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


MORE_WORDS = {"more", "next", "continue"}
LABEL_ROOM = 20  # room for " (10/12, text MORE)" (19 chars) plus a margin


def _cut(text, size):
    """Split point at or before size: prefer a sentence end, then a space."""
    if len(text) <= size:
        return len(text)
    window = text[:size + 1]
    for sep in (". ", "? ", "! "):
        i = window.rfind(sep)
        if i >= size // 2:
            return i + 1
    i = window.rfind(" ")
    return i if i > 0 else size


def split_parts(text, size=None):
    """Split a cleaned answer into SMS-sized parts on sentence/word boundaries, labelled (n/N)."""
    size = (size or MAX_CHARS) - LABEL_ROOM
    parts = []
    while text:
        n = _cut(text, size)
        parts.append(text[:n].strip())
        text = text[n:].strip()
    if len(parts) == 1:
        return parts
    total = len(parts)
    return [f"{p} ({i}/{total}, text MORE)" if i < total else f"{p} ({i}/{total})"
            for i, p in enumerate(parts, 1)]

# ---------------------------------------------------------------- offline fallback cache


def _words(text):
    stop = {"a", "an", "the", "is", "are", "was", "what", "why", "how", "of", "to", "in", "on", "for",
            "and", "or", "do", "does", "i", "me", "my", "you", "it", "be", "can", "please", "tell"}
    return {w for w in "".join(c.lower() if c.isalnum() else " " for c in text).split() if w not in stop}


def load_cache():
    try:
        with open(CACHE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def remember(question, answer):
    cache = [e for e in load_cache() if e["q"].lower() != question.lower()]
    cache.append({"q": question, "a": answer})
    _save_json(CACHE_FILE, cache[-CACHE_SIZE:])


def cached_answer(question):
    """Closest earlier answer (Jaccard similarity of question words), or None."""
    want = _words(question)
    if not want:
        return None
    best, best_score = None, 0.0
    for e in load_cache():
        have = _words(e["q"])
        score = len(want & have) / len(want | have) if have else 0.0
        if score > best_score:
            best, best_score = e, score
    return best["a"] if best and best_score >= CACHE_MIN_SIMILARITY else None

# ---------------------------------------------------------------- conversation memory


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_json(path, data):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # never world-readable
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def save_state(state):
    _save_json(STATE_FILE, state)


def get_history(state, key):
    conv = state.get(key)
    if not conv or time.time() - conv["updated"] > CONTEXT_IDLE_MINUTES * 60:
        return []
    return conv["turns"]


def add_turn(state, key, question, answer, pending=()):
    turns = get_history(state, key) + [[question, answer]]
    state[key] = {"updated": time.time(), "turns": turns[-CONTEXT_TURNS:], "pending": list(pending)}
    save_state(state)


def pop_pending(state, number, trigger=None):
    """Next unsent part of the last long answer for this number (optionally for one trigger)."""
    keys = [f"{number}|{trigger}"] if trigger else [k for k in state if k.startswith(f"{number}|")]
    keys = [k for k in keys if state.get(k, {}).get("pending")]
    if not keys:
        return None
    key = max(keys, key=lambda k: state[k]["updated"])
    part = state[key]["pending"].pop(0)
    save_state(state)
    return part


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
        "options": {"num_predict": 400},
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


class Gateway:
    """Talks to the gateway phone, falling back to a second address if the primary is unreachable.

    Only connection problems (refused, timeout, no route) trigger the fallback. HTTP errors such as
    401 come from the phone itself, so they're raised as they are.
    """

    def __init__(self, primary, fallback=""):
        self.primary, self.fallback = primary, fallback
        self.active = primary
        self.last_primary_try = 0.0

    def _urls(self):
        if not self.fallback:
            return [self.primary]
        if self.active == self.fallback and time.time() - self.last_primary_try < PRIMARY_RETRY_SECONDS:
            return [self.fallback]           # don't wait on a dead primary every poll
        return [self.primary, self.fallback]

    def request(self, method, path, body=None, timeout=20):
        last_error = None
        for base in self._urls():
            if base == self.primary:
                self.last_primary_try = time.time()
            try:
                result = _http(method, base + path, body, headers=_auth_header(),
                               timeout=timeout if base == self.fallback or not self.fallback else min(timeout, 8))
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, OSError) as e:
                last_error = e
                continue
            if base != self.active:
                print(f"gateway: now using {'fallback' if base == self.fallback else 'primary'} {base}", flush=True)
                self.active = base
            return result
        raise last_error


GATEWAY = Gateway(GATEWAY_URL, GATEWAY_FALLBACK_URL)


def send_sms(number, text):
    return GATEWAY.request("POST", "/messages",
                           {"textMessage": {"text": text}, "phoneNumbers": [number]}, timeout=30)


HERE = os.path.dirname(os.path.abspath(__file__))
MARK_DIR = os.environ.get("MARK_DIR", HERE)  # where sleeper.py looks for signal files


def mark(name):
    """Signal files for sleeper.py: .last_poll, .last_activity, .busy."""
    path = os.path.join(MARK_DIR, name)
    with open(path, "a"):
        os.utime(path)


def fetch_inbox(since_iso):
    q = urllib.parse.urlencode({"type": "SMS", "limit": 50, "from": since_iso})
    return GATEWAY.request("GET", f"/inbox?{q}", timeout=20)


def handle(msg, state, limiter):
    number = msg.get("sender", "")
    if number not in ALLOWED:
        print(f"ignored sender {number}", flush=True)
        return
    text = msg.get("contentPreview", "")
    trigger, question = route(text)
    if not trigger:
        if text.strip().lower().rstrip(".!") in MORE_WORDS:
            trigger, question = "", "more"      # continue whichever answer is waiting
        else:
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
    command = question.lower().rstrip(".!")
    if command in MORE_WORDS:
        answer = pop_pending(state, number, trigger or None) or "Nothing more to send. Ask a new question."
    elif command in RESET_WORDS:
        state.pop(key, None)
        save_state(state)
        answer = f"OK, new {trigger.upper()} conversation started."
    else:
        history = get_history(state, key)
        print(f"<- {number} [{trigger}, {len(history)} earlier]: {question}", flush=True)
        try:
            full = shorten(BACKENDS[trigger](question, history))
            parts = split_parts(full)
            answer = parts[0]
            add_turn(state, key, question, full, pending=parts[1:])
            remember(question, full)
        except Exception as e:
            print(f"model error: {e}", flush=True)
            cached = cached_answer(question)
            if cached:
                parts = split_parts("(offline answer) " + cached)
                answer = parts[0]
                add_turn(state, key, question, cached, pending=parts[1:])
            else:
                answer = "Sorry, the model failed to answer, and there's no saved answer to a similar question."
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
    print(f"polling {GATEWAY_URL}" + (f" (fallback {GATEWAY_FALLBACK_URL})" if GATEWAY_FALLBACK_URL else "")
          + f" every {POLL_SECONDS}s; allowed={sorted(ALLOWED)}; "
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
