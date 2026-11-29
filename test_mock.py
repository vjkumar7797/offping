#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 vjkumar7797. Free for non-commercial use; see LICENSE.
"""End-to-end test without a phone: fake gateway inbox + real bridge + real Ollama."""
import json, os, subprocess, sys, tempfile, time, threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import bridge  # noqa: E402
bridge.SMS_PIN = ""  # unit checks below pass pins explicitly; ignore any PIN in the environment

# --- unit checks: SMS cleanup and routing
assert bridge.gsm_clean("It’s “fine” — really… 😏🚀 naïve") == 'It\'s "fine" - really... naive', \
    bridge.gsm_clean("It’s “fine” — really… 😏🚀 naïve")
assert bridge.route("AIPRO hi") == ("aipro", "hi")
assert bridge.route("claude hi") == (None, None)
assert bridge.route("AI") == (None, None)
assert len(bridge.shorten("x" * 1000)) == bridge.MAX_CHARS
# PIN: required right after the trigger when configured; wrong or missing PIN is ignored
assert bridge.route("AI 4821 hello", pin="4821") == ("ai", "hello")
assert bridge.route("AI 1111 hello", pin="4821") == (None, None)
assert bridge.route("AI hello there", pin="4821") == (None, None)
assert bridge.route("AI 4821", pin="4821") == (None, None)
assert bridge.route("AI hello", pin="") == ("ai", "hello")
# Rate limits: per sender per hour, and total per day
rl = bridge.RateLimiter(per_hour=2, per_day=3)
assert [rl.allow("a", now=t) for t in (0, 1, 2)] == [True, True, False]
assert rl.allow("a", now=3601) is True            # hour window passed
assert rl.allow("b", now=3602) is False           # daily total (3) reached
print("PASS unit checks (cleanup, routing, PIN, rate limits)")

# --- end to end
ME, STRANGER = "+919999999999", "+911111111111"
inbox, sent = [], []
n = 0

def add(sender, text):
    global n
    n += 1
    inbox.append({"id": str(n), "sender": sender, "contentPreview": text, "type": "SMS",
                  "createdAt": datetime.now(timezone.utc).isoformat(timespec="milliseconds")})

def wait_for(count, timeout=180):
    for _ in range(timeout):
        if len(sent) >= count:
            return
        time.sleep(1)
    raise AssertionError(f"waited for {count} replies, got {len(sent)}: {sent}")

class FakeGateway(BaseHTTPRequestHandler):
    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        since = q.get("from", [""])[0]
        rows = [m for m in inbox if m["createdAt"] >= since] if self.path.startswith("/inbox") else []
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps(rows).encode())
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/messages":
            sent.append(body)
        self.send_response(202); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass

gw = HTTPServer(("127.0.0.1", 8091), FakeGateway)
threading.Thread(target=gw.serve_forever, daemon=True).start()

state_dir = tempfile.mkdtemp()
env = dict(os.environ, GATEWAY_URL="http://127.0.0.1:8091", GATEWAY_PASS="x",
           ALLOWED_NUMBERS=ME, POLL_SECONDS="1", STATE_FILE=os.path.join(state_dir, "c.json"),
           SMS_PIN="", MARK_DIR=state_dir)
proc = subprocess.Popen([sys.executable, os.path.join(here, "bridge.py")], env=env)
time.sleep(1.5)

try:
    add(STRANGER, "AI hello")                       # not allowed -> ignored
    add(ME, "hi mom")                               # no trigger -> ignored
    add(ME, "AI My name is Ravi. Just say OK.")
    wait_for(1)
    add(ME, "AI What is my name?")                  # needs context
    wait_for(2)
    reply = sent[1]["textMessage"]["text"]
    assert "ravi" in reply.lower(), f"context lost: {reply!r}"
    print("PASS context:", reply)

    add(ME, "AI new")
    wait_for(3)
    assert "new AI conversation" in sent[2]["textMessage"]["text"], sent[2]
    add(ME, "AI What is my name? If you don't know, say UNKNOWN.")
    wait_for(4)
    reply = sent[3]["textMessage"]["text"]
    assert "ravi" not in reply.lower(), f"reset failed: {reply!r}"
    print("PASS reset:", reply)

    time.sleep(3)
    assert len(sent) == 4, f"unexpected extra replies: {sent[4:]}"
    assert all(m["phoneNumbers"] == [ME] for m in sent)
    for m in sent:
        t = m["textMessage"]["text"]
        assert all(c in bridge.GSM7 for c in t), f"non-GSM char in {t!r}"
    print("PASS all replies GSM-7 only, no stranger replies")
finally:
    proc.terminate()
