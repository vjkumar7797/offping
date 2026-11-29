#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2026 vjkumar7797. Free for non-commercial use; see LICENSE.
"""Sleep the server when SMS traffic is quiet; wake it on a timer to check for new texts.

Runs as root (systemd: offping-sleeper.service). Cooperates with bridge.py through files
in the bridge folder:
  .last_activity  touched when a text is answered
  .last_poll      touched after every successful inbox check
  .busy           exists while a text is being answered

Loop:
  - stay awake while a text was answered in the last IDLE_SECONDS (default 300),
    while the bridge is busy, while someone is logged in over SSH, or while
    .stay_awake exists;
  - after waking, wait until the bridge has checked the inbox at least once
    (up to WAKE_GRACE seconds) so texts that arrived during sleep get seen;
  - otherwise: rtcwake -m mem -s WAKE_EVERY (deep sleep, RTC alarm wakes it).
"""
import os
import subprocess
import sys
import time

DIR = os.environ.get("BRIDGE_DIR", "/home/YOUR_USER/offping")
IDLE_SECONDS = int(os.environ.get("IDLE_SECONDS", "300"))
WAKE_EVERY = int(os.environ.get("WAKE_EVERY", "120"))
WAKE_GRACE = int(os.environ.get("WAKE_GRACE", "60"))
CHECK_EVERY = 5
DRY_RUN = os.environ.get("DRY_RUN") == "1"


def mtime(name):
    try:
        return os.path.getmtime(os.path.join(DIR, name))
    except OSError:
        return 0.0


def exists(name):
    return os.path.exists(os.path.join(DIR, name))


def ssh_sessions():
    """True if anyone is logged in over SSH (keeps the machine up while it's being administered)."""
    try:
        out = subprocess.run(["loginctl", "list-sessions", "--no-legend"],
                             capture_output=True, text=True).stdout
    except OSError:
        return False
    for line in out.splitlines():
        sid = line.split()[0] if line.split() else ""
        props = subprocess.run(["loginctl", "show-session", sid, "-p", "Service", "-p", "State"],
                               capture_output=True, text=True).stdout
        if "Service=sshd" in props and "State=active" in props:
            return True
    return False


def reason_to_stay_awake(now, woke_at):
    if exists(".stay_awake"):
        return ".stay_awake file present"
    if exists(".busy"):
        return "bridge is answering a text"
    if now - mtime(".last_activity") < IDLE_SECONDS:
        return f"text answered {int(now - mtime('.last_activity'))}s ago"
    if mtime(".last_poll") < woke_at and now - woke_at < WAKE_GRACE:
        return "waiting for the bridge's first inbox check since waking"
    if ssh_sessions():
        return "SSH session open"
    return None


def sleep_now():
    print(f"quiet: sleeping, RTC wake in {WAKE_EVERY}s", flush=True)
    if DRY_RUN:
        return
    subprocess.run(["rtcwake", "-m", "mem", "-s", str(WAKE_EVERY)], check=False,
                   stdout=subprocess.DEVNULL)


def main():
    print(f"sleeper: idle {IDLE_SECONDS}s, wake every {WAKE_EVERY}s, grace {WAKE_GRACE}s, dir {DIR}"
          + (" (DRY RUN)" if DRY_RUN else ""), flush=True)
    woke_at = time.time()
    last_reason = None
    while True:
        now = time.time()
        reason = reason_to_stay_awake(now, woke_at)
        if reason is None:
            sleep_now()
            woke_at = time.time()
            print("woke", flush=True)
            last_reason = None
            if DRY_RUN:
                sys.exit(0)
        elif reason != last_reason and not reason.startswith("text answered"):
            print(f"awake: {reason}", flush=True)
            last_reason = reason
        time.sleep(CHECK_EVERY)


if __name__ == "__main__":
    main()
