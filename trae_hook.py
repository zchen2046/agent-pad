#!/usr/bin/env python3
"""TRAE hook entry point: forward TRAE hook events to the Agent Pad server and translate the answer
back into TRAE's output format.

Differences from hook.py (Claude Code), per TRAE's official "Hook configuration reference":
  - TRAE has no PermissionRequest event. Approvals go through PreToolUse, and you limit which tools
    are gated with a `matcher` in hooks.json;
  - the PreToolUse result is hookSpecificOutput.permissionDecision (allow / deny / ask), not Claude's
    decision.behavior;
  - "Stop" is expressed as {"continue": false, "stopReason": ...} (the docs: `continue` takes
    precedence over event-specific decisions);
  - UserPromptSubmit / PostToolUse return queued iPad messages as additionalContext;
  - Stop works like Claude Code's: {"decision": "block", "reason": ...}.

Iron rule: on ANY failure (server down, network error, wrong token, input is not JSON) exit 0 silently
and print nothing. For PreToolUse that means "no decision", so TRAE continues with its own confirmation
flow and is never left hanging.

Environment variables (optional):
  AGENTPAD_URL            server address, default http://127.0.0.1:8765
  AGENTPAD_TOKEN          token; if unset, read <AGENTPAD_DATA_DIR or ~/.agentpad>/token
  AGENTPAD_TRAE_PERM_MAX  max seconds to wait on a PreToolUse, default 125 (must be >= the server's
                          AGENTPAD_PERM_TIMEOUT and < this hook's timeout in hooks.json)
  AGENTPAD_TRAE_STOP_MAX  max seconds to wait on a Stop event, default 60 (same rule)
  AGENTPAD_AGENT          agent name shown on the pad, default "Trae"
"""
import json
import os
import sys
import urllib.request

GATE_EVENT = "PreToolUse"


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


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            return 0
        ev = payload.get("hook_event_name") or ""
        payload["agent"] = os.environ.get("AGENTPAD_AGENT", "Trae")
        base = os.environ.get("AGENTPAD_URL", "http://127.0.0.1:8765").rstrip("/")
        if ev == GATE_EVENT:
            path, timeout = "/hook/permission", float(os.environ.get("AGENTPAD_TRAE_PERM_MAX", "125"))
        elif ev == "Stop":
            path, timeout = "/hook/event", float(os.environ.get("AGENTPAD_TRAE_STOP_MAX", "60"))
        else:
            path, timeout = "/hook/event", 4.0
        req = urllib.request.Request(
            base + path, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-Token": token()})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read().decode("utf-8"))
        action = resp.get("action")
        if ev == GATE_EVENT:
            if action == "allow":
                emit({"hookSpecificOutput": {"hookEventName": GATE_EVENT,
                                             "permissionDecision": "allow"}})
            elif action == "deny":
                emit({"hookSpecificOutput": {
                    "hookEventName": GATE_EVENT, "permissionDecision": "deny",
                    "permissionDecisionReason": resp.get("message") or "Denied from Agent Pad (iPad)."}})
            elif action == "stop":
                # TRAE has no permissionDecision=interrupt; end the turn with continue:false
                emit({"continue": False,
                      "stopReason": resp.get("message") or "Stopped from Agent Pad (iPad)."})
        elif ev == "Stop" and action == "continue":
            emit({"decision": "block", "reason": resp.get("reason") or "Please continue."})
        elif ev in ("UserPromptSubmit", "PostToolUse") and action == "inject" and resp.get("text"):
            # messages queued on the iPad: hand them to TRAE as additional context
            emit({"hookSpecificOutput": {"hookEventName": ev, "additionalContext": resp["text"]}})
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
