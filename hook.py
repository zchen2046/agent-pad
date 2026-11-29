#!/usr/bin/env python3
"""Claude Code hook entry point: read the event JSON on stdin, forward it to the Agent Pad
server, and translate the answer back into hook output.

Iron rule: on ANY failure (server down, network error, wrong token) exit 0 silently and print nothing.
For PermissionRequest that means "no decision", so Claude Code shows its normal terminal
permission dialog and is never left hanging.

Environment variables (optional):
  AGENTPAD_URL        server address, default http://127.0.0.1:8765
  AGENTPAD_TOKEN      token; if unset, read <AGENTPAD_DATA_DIR or ~/.agentpad>/token
  AGENTPAD_PERM_MAX   max seconds this script waits on a permission request, default 125
                      (must be >= the server's AGENTPAD_PERM_TIMEOUT and < this hook's timeout in settings.json)
  AGENTPAD_STOP_MAX   max seconds to wait on a Stop event, default 60 (same rule)
  AGENTPAD_AGENT      agent name shown on the pad, default "Claude Code"
"""
import json
import os
import sys
import urllib.request


def token():
    t = os.environ.get("AGENTPAD_TOKEN")
    if t:
        return t
    d = os.path.expanduser(os.environ.get("AGENTPAD_DATA_DIR", "~/.agentpad"))
    try:
        with open(os.path.join(d, "token"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        ev = payload.get("hook_event_name") or ""
        payload["agent"] = os.environ.get("AGENTPAD_AGENT", "Claude Code")
        base = os.environ.get("AGENTPAD_URL", "http://127.0.0.1:8765").rstrip("/")
        if ev == "PermissionRequest":
            path, timeout = "/hook/permission", float(os.environ.get("AGENTPAD_PERM_MAX", "125"))
        elif ev == "Stop":
            path, timeout = "/hook/event", float(os.environ.get("AGENTPAD_STOP_MAX", "60"))
        else:
            path, timeout = "/hook/event", 4.0
        req = urllib.request.Request(
            base + path, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-Token": token()})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read().decode("utf-8"))
        action = resp.get("action")
        if ev == "PermissionRequest":
            if action == "allow":
                decision = {"behavior": "allow"}
            elif action == "stop":
                # the server reports "Stop" as its own action; for Claude Code that is deny + interrupt
                decision = {"behavior": "deny", "interrupt": True,
                            "message": resp.get("message") or "Denied from Agent Pad."}
            elif action == "deny":
                decision = {"behavior": "deny", "message": resp.get("message") or "Denied from Agent Pad."}
            else:
                return 0
            sys.stdout.write(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PermissionRequest", "decision": decision}}))
        elif ev == "Stop" and action == "continue":
            sys.stdout.write(json.dumps({"decision": "block", "reason": resp.get("reason") or "Please continue."}))
        elif ev in ("UserPromptSubmit", "PostToolUse") and action == "inject" and resp.get("text"):
            # messages queued on the iPad: hand them to Claude as additional context (after the next tool call / at the next prompt)
            sys.stdout.write(json.dumps({"hookSpecificOutput": {
                "hookEventName": ev, "additionalContext": resp["text"]}}))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
