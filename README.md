# Agent Pad

**Approve Claude Code permission prompts — and talk back — from an old iPad (or any browser) on your LAN.**

English | [简体中文](README.zh-CN.md)

[![CI](https://github.com/zchen2046/agent-pad/actions/workflows/ci.yml/badge.svg)](https://github.com/zchen2046/agent-pad/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

Agent Pad turns a spare tablet into a small dashboard and remote control for [Claude Code](https://code.claude.com) (and, experimentally, [TRAE](https://docs.trae.ai/ide/hook-configuration-reference)): the screen changes colour with Claude's state, shows the command it wants to run, and gives you big **Approve / Deny / Stop / Continue** buttons plus a box to type (or dictate) a reply.

It was built for an **iPad 4 running iOS 10.3.3** — hardware that can no longer run modern apps — so the page is plain ES5 + `XMLHttpRequest` (about 16 KB, no framework) and the server is a single Python file using only the standard library. Everything stays on your local network: no cloud, no account, no push service.

| Needs approval | Claude replied |
|---|---|
| ![Approval screen](docs/approval.png) | ![Done screen](docs/done.png) |

## Features

- **Live status** — grey idle, blue working, orange waiting for approval, green done, red error/timeout. Shows the project name and Claude's latest output.
- **Remote approve / deny** — the `PermissionRequest` hook blocks until you tap a button. Every request has a unique ID; a stale or repeated tap does nothing (HTTP 409).
- **Talk back** — type or use the keyboard's dictation key. The text is delivered the best way available: as the reason for a denial, as the next instruction after a turn ends, or queued until Claude's next tool call.
- **Never hangs Claude Code** — if the server is down, the token is wrong, or nobody answers in time, the hook falls back to Claude Code's normal terminal prompt (or denies, if you prefer).
- **LAN only** — token auth on every endpoint, plus clients outside private address ranges are rejected before the token is even checked.
- **Zero dependencies** — Python 3.9+ standard library. English and 简体中文 UI, chosen from the device language.
- **Audit log** — every request, decision, timeout and message is written to a log file.

## How it works

```
Claude Code ──hook──> hook.py ──HTTP──> server.py <──2 s polling── iPad (pad.html)
                         ▲                  │
                         └── allow / deny ──┘   (the hook blocks until a button is pressed)
```

Claude Code calls `hook.py` on these events. `hook.py` forwards the JSON to the server and prints the answer in the format Claude Code expects. (TRAE uses `trae_hook.py` and `PreToolUse` instead of `PermissionRequest` — see [Using it with TRAE](#using-it-with-trae-experimental).)

| Event | What Agent Pad does |
|---|---|
| `PermissionRequest` | Show the request on the iPad, **block** until Approve / Deny / Stop (or timeout), then answer `allow` / `deny` |
| `Stop` | Mark the turn as done, show Claude's last message, optionally hold open a short "Continue" window |
| `UserPromptSubmit`, `PostToolUse` | Mark the session as working; deliver queued messages as additional context |
| `Notification` | Display the notification text (it cannot make decisions) |

## Quick start

**Requirements:** Python 3.9+, Claude Code with hook support, and a device with a browser on the same network.

**1. Start the server**

```bash
git clone https://github.com/zchen2046/agent-pad.git
cd agent-pad
python3 server.py
```

On first start it creates an access token (stored in `~/.agentpad/token`, mode 600) and prints the address to open:

```
Open on your iPad: http://192.168.1.20:8765/?token=...
```

**2. Open that address on the iPad.** Add it to the home screen for full-screen use. On the iPad set *Settings → Display & Brightness → Auto-Lock → Never* and keep it plugged in (iOS 10 has no Wake Lock API).

**3. Connect Claude Code.** Try it for a single session first, without touching your global settings. Copy `settings.example.json`, replace `/path/to/agent-pad` with the real path, then:

```bash
claude --settings /path/to/your-copy-of/settings.example.json
```

Ask Claude to do something that needs permission. The iPad turns orange within a couple of seconds. Tap **Approve** and the terminal prompt never appears.

To make it permanent, merge the `hooks` block into `~/.claude/settings.json` (all projects) or `.claude/settings.json` (one project). **Merge, don't overwrite** — keep your existing settings.

No Claude Code session handy? Simulate a request:

```bash
echo '{"session_id":"t1","cwd":"/tmp/demo","hook_event_name":"PermissionRequest","tool_name":"Bash","tool_input":{"command":"rm -rf build/"}}' | python3 hook.py
```

The iPad turns orange; tap Approve and the command prints an `allow` decision.

## Using it with TRAE (experimental)

TRAE has no `PermissionRequest` event. Its hook system ([official reference](https://docs.trae.ai/ide/hook-configuration-reference)) gates tool calls through `PreToolUse` instead, and its output fields differ from Claude Code's — so TRAE uses its own entry point, **`trae_hook.py`**. Both agents can share one server; the pad shows which agent a request comes from (for example `Trae · Project: my-app`).

1. **Start the server** exactly as above.
2. **Add the hooks.** Merge `hooks.trae.example.json` into TRAE's `hooks.json` (replace `/path/to/agent-pad` with the real path). Per TRAE's docs the file is `~/.trae/hooks.json` for global hooks (Windows: `%userprofile%/.trae/hooks.json`) or `<project>/.trae/hooks.json` for one project; the Chinese edition (TRAE CN) uses `~/.trae-cn/hooks.json`. Settings → Hooks can open the file for you. **Merge, don't overwrite.**
3. **Open the pad** on the iPad as usual.

Good to know:

- The example only asks for approval on `"matcher": "RunCommand"` (terminal commands). Use `"RunCommand|Write|Edit"` to include file writes, or `".*"` for every tool. Unlike Claude Code's `PermissionRequest` (fires only when a permission is needed), `PreToolUse` fires on **every** matching call — the wider the matcher, the more you will be interrupted.
- Don't use TRAE's "import hooks from Claude Code" switch to reuse the Claude setup: TRAE's docs warn that input/output fields of same-named events can differ, and if both are enabled TRAE runs them combined.
- Timeouts: server `AGENTPAD_PERM_TIMEOUT` (120) < `AGENTPAD_TRAE_PERM_MAX` (125) ≤ the `timeout` in `hooks.json` (130). TRAE's default hook timeout is only 30 s, so keep the explicit timeouts from the example. The example's Stop group sets `"loop_limit": 8` (TRAE's default is 5).
- If your hooks cannot reach `127.0.0.1:8765` (for example because they run sandboxed), set `AGENTPAD_URL` for the hook accordingly.

How the two agents differ:

| | Claude Code | TRAE |
|---|---|---|
| Approval event | `PermissionRequest` (only when permission is needed) | `PreToolUse` (every matching tool call) |
| Approve | `decision.behavior = allow` | `permissionDecision = allow` |
| Deny | `behavior = deny` + message | `permissionDecision = deny` + `permissionDecisionReason` |
| Stop | `deny` + `interrupt: true` | `{"continue": false, "stopReason": …}` |
| Queued messages | `additionalContext` | same (`UserPromptSubmit` / `PostToolUse`) |
| Continue | Stop hook `decision: block` | same |
| Shell tool name | `Bash` | `RunCommand` |

**Status:** implemented against TRAE's official hook reference and covered by simulated tests, but **not yet verified in a live TRAE session**. Reports welcome.

## The buttons — what they really do

| Button | Available when | Effect |
|---|---|---|
| **Approve** | a permission request is pending | hook returns `allow`; no terminal prompt |
| **Deny** | a permission request is pending | hook returns `deny` with a message; Claude knows and may try something else |
| **Stop** | a permission request is pending | `deny` with `interrupt: true` — denies and ends the turn |
| **Continue** | only inside the short window after Claude finishes a turn | Stop hook returns `decision: "block"` with a reason, so Claude keeps going |

Two limits come from how Claude Code hooks work — they are not bugs:

- **Stop cannot interrupt Claude while it is working.** A hook can only intervene at a permission request. With nothing pending, the button is greyed out.
- **Continue works by holding the Stop hook open.** After a turn ends the server keeps a window open (`AGENTPAD_STOP_WAIT`, default 30 s). Claude Code waits on that hook meanwhile. If you usually type in the terminal, set it to `0`. Claude Code also caps consecutive Stop-blocks (8 per its docs).

## Replying with text

The box at the top changes what the send button does, depending on Claude's state:

| Claude is… | Button | How the text arrives |
|---|---|---|
| waiting for approval | **Deny + note** | denies the request; your text is the reason Claude sees |
| inside the Continue window | **Send & continue** | your text becomes Claude's next instruction |
| working or idle | **Send (queue)** | queued (max 5 per session); delivered as additional context after the next tool call, immediately at the end of the turn, or at your next prompt |

If Claude is fully idle no hook is running, so nothing can be pushed — the message waits for the next hook. (Making it work at any time would need something like `tmux send-keys`; not implemented.)
If the state changes while you type, the server rejects the stale send (409) and **keeps your text** so you can tap again.

Voice: iOS 10 Safari has no web speech API, so use the **dictation (microphone) key on the iPad keyboard**. This needs internet and is not verified on a device yet.

## Configuration

Environment variables, set when starting `server.py`:

| Variable | Default | Meaning |
|---|---|---|
| `AGENTPAD_PORT` | `8765` | port |
| `AGENTPAD_HOST` | `0.0.0.0` | listen address (`127.0.0.1` = this machine only) |
| `AGENTPAD_TOKEN` | generated | access token (otherwise read from / written to `<DATA_DIR>/token`) |
| `AGENTPAD_DATA_DIR` | `~/.agentpad` | token and log location |
| `AGENTPAD_ALLOW_NETS` | empty | extra allowed client networks, comma-separated CIDRs (e.g. `100.64.0.0/10` for Tailscale) |
| `AGENTPAD_PERM_TIMEOUT` | `120` | seconds to wait for an answer to a permission request |
| `AGENTPAD_TIMEOUT_ACTION` | `terminal` | on timeout: `terminal` = fall back to the terminal prompt, `deny` = deny |
| `AGENTPAD_STOP_WAIT` | `30` | seconds the Continue window stays open; `0` disables it |
| `AGENTPAD_CONTINUE_REASON` | `Please continue.` | what Claude is told when you tap Continue without text |

`hook.py` reads `AGENTPAD_URL` (default `http://127.0.0.1:8765`), `AGENTPAD_TOKEN` (else `~/.agentpad/token`) and `AGENTPAD_AGENT` (the name shown on the pad, default `Claude Code`; `trae_hook.py` defaults to `Trae`). Add `?lang=en` or `?lang=zh` to the page URL to override the UI language.

### Timeout ordering

```
server AGENTPAD_PERM_TIMEOUT (120)  <  hook.py AGENTPAD_PERM_MAX (125)  <  "timeout" for the hook in settings.json (130)
```

If you raise the first, raise the others too (same idea for Stop: `AGENTPAD_STOP_MAX` 60 < settings 65, so keep the window under 55 s). The example settings are already consistent with the defaults.

### What keeps it from hanging Claude Code

- Server down, unreachable or wrong token → the hook exits silently with status 0 → Claude Code shows its normal terminal prompt.
- Timeout → same fallback by default (`terminal`), or a denial with `AGENTPAD_TIMEOUT_ACTION=deny`.
- The hook process is killed (you pressed Esc in the terminal) → the server notices the closed connection within about a second and withdraws the request, so no ghost request stays on the iPad.
- `AskUserQuestion` is always handed back to the terminal — approving it remotely would skip its option picker.

## Security model

Read this before using it.

- **Plain HTTP, on purpose.** iOS 10's TLS stack cannot talk to modern servers. Anyone on the same network segment can read the traffic, **including the token**. Use it only on a network you trust (home or a private office), never on shared or public Wi-Fi, and never forward its port to the internet.
- **A token is required for everything**, including the page itself. Missing or wrong token → 401. It is compared in constant time. It stops casual and accidental access; it does not stop someone who can sniff your network.
- **Source filtering.** Only loopback, private (10/8, 172.16/12, 192.168/16, IPv6 ULA) and link-local clients are served; anything else gets 403 before the token is looked at, and is logged. This protects against an accidental port-forward; it does **not** protect against a malicious device inside your LAN.
- **What a stolen token allows.** Whoever holds it can approve or deny Claude Code's tool calls — i.e. run commands as you — and send instructions to Claude. Treat the URL like a password: don't paste it in screenshots or chat, and delete `~/.agentpad/token` (then restart) to rotate it.
- Each request has a unique ID, so a delayed or repeated tap can never approve a different request.
- The log (`~/.agentpad/agentpad.log`) records requests, decisions, timeouts, rejected clients and the first 120 characters of messages — never the token.

Found a vulnerability? See [SECURITY.md](SECURITY.md).

## Compatibility and status

- Built and tested by the author with an **iPad 4, iOS 10.3.3 (Safari)** and **Claude Code 2.1.97** on macOS. The test suite also runs on Linux in CI. Windows is untested.
- Keyboard dictation from the iPad is **not verified** on a device.
- TRAE support is **experimental**: not yet verified in a live TRAE session (see above).
- Claude Code's and TRAE's hook behaviour can change between versions. If something breaks after an upgrade, please open an issue with your Claude Code version.
- Not implemented: switching between several simultaneous sessions (the server tracks them; the page shows the one with a pending request, else the most recent), dynamic buttons for multiple-choice questions, preset commands, sound alerts, history page.

## Testing

```bash
python3 test_sim.py
```

Starts a temporary server on a random port and drives the real `hook.py` the way Claude Code does (JSON on stdin), while simulating iPad taps. It covers authentication, approve/deny/stop, stale IDs, timeouts, server-down fallback, disconnected hooks, the Continue window, all three message paths, the LAN filter, bilingual output, and checks that `pad.html` contains no ES6+ syntax.

## Alternatives

- Claude Code's built-in **Remote Control** with the Claude mobile app — the official route, if your phone/tablet can run the app and you are happy to go through the cloud.
- Push-notification based tools such as [claude-remote-approver](https://github.com/yuuichieguchi/claude-remote-approver) (ntfy), [claude-ntfy-hook](https://github.com/nickknissen/claude-ntfy-hook) and [claude-tg](https://github.com/kokhp/claude-tg) (Telegram).

Agent Pad's niche: **LAN-only, no account or cloud, and works on browsers too old for modern apps** — a dedicated, always-on status panel.

## Contributing

Issues and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). If you change one README, please update the other.

## License

[MIT](LICENSE)

## Disclaimer

Agent Pad is an independent, community project. It is not affiliated with, endorsed by, or sponsored by Anthropic. "Claude" and "Claude Code" are trademarks of Anthropic, PBC and are used here only to describe compatibility.
