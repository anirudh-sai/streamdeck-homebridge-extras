#!/usr/bin/env python3
"""Claude Code status for the Stream Deck "Claude" action (standard library only).

Two modes, both reading the JSON Claude Code sends on stdin:

  claude_status.py hook         a Claude Code hook (every event it is set up for): records what
                                this session is doing in ~/.claude/streamdeck-status/sessions/
  claude_status.py statusline   the Claude Code status line: records the plan usage (5-hour and
                                weekly limits) in ~/.claude/streamdeck-status/usage.json, and
                                prints a short line for the terminal

The Now Playing helper reads that folder (GET /claude). Nothing here may ever fail loudly or
slow Claude Code down, so every error is swallowed.
"""

import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.expanduser("~/.claude/streamdeck-status")
SESSIONS = os.path.join(ROOT, "sessions")

# hook_event_name -> what the session is doing now.
STATES = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "SubagentStop": "working",
    "PreCompact": "working",
    "PermissionRequest": "waiting",
    "Stop": "idle",
}

# Notification types that mean Claude is waiting for the person.
WAITING_NOTIFICATIONS = {"permission_prompt", "elicitation_dialog"}


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(handle, "w") as out:
        json.dump(data, out)
    os.replace(temp, path)


def claude_pid():
    """The nearest ancestor process that is Claude Code (0: not found)."""
    pid = os.getppid()
    for _ in range(8):
        try:
            line = subprocess.run(
                ["ps", "-o", "ppid=,comm=", "-p", str(pid)],
                capture_output=True, text=True, timeout=2,
            ).stdout.strip()
            parent, _, command = line.partition(" ")
            if os.path.basename(command.strip()) in ("claude", "claude-code"):
                return pid
            pid = int(parent)
        except Exception:
            return 0
        if pid <= 1:
            break
    return 0


def hook(data):
    session = str(data.get("session_id") or "")
    event = data.get("hook_event_name") or ""
    if not session or "/" in session:
        return
    path = os.path.join(SESSIONS, session + ".json")
    if event == "SessionEnd":
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    if event == "Notification":
        kind = data.get("notification_type") or ""
        if kind in WAITING_NOTIFICATIONS:
            state = "waiting"
        elif kind == "idle_prompt":
            state = "idle"
        else:
            return
    elif event in STATES:
        state = STATES[event]
    else:
        return
    previous = {}
    try:
        with open(path) as stored:
            previous = json.load(stored)
    except Exception:
        pass
    now = time.time()
    write_json(path, {
        "id": session,
        "cwd": data.get("cwd") or previous.get("cwd") or "",
        "state": state,
        # When the state last changed (not when the last event came).
        "since": previous.get("since", now) if previous.get("state") == state else now,
        "at": now,
        "pid": previous.get("pid") or claude_pid(),
    })


def percent(limit):
    value = (limit or {}).get("used_percentage")
    return round(value) if isinstance(value, (int, float)) else None


def statusline(data):
    limits = data.get("rate_limits") or {}
    five, week = limits.get("five_hour"), limits.get("seven_day")
    if five or week:
        write_json(os.path.join(ROOT, "usage.json"), {
            "at": time.time(),
            "fiveHour": {"pct": percent(five), "resetsAt": (five or {}).get("resets_at")},
            "sevenDay": {"pct": percent(week), "resetsAt": (week or {}).get("resets_at")},
        })
    parts = []
    name = (data.get("model") or {}).get("display_name")
    if name:
        parts.append(name)
    if percent(five) is not None:
        parts.append(f"5h {percent(five)}%")
    if percent(week) is not None:
        parts.append(f"7d {percent(week)}%")
    print(" · ".join(parts))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    try:
        if mode == "hook":
            hook(data)
        elif mode == "statusline":
            statusline(data)
    except Exception:
        pass


if __name__ == "__main__":
    main()
