# Contributing to Agent Pad

Thanks for considering a contribution! Bug reports, compatibility notes (other devices / Claude Code versions) and pull requests are all welcome. For anything bigger than a small fix, please open an issue first so we can agree on the approach.

## Ground rules

- **Server and hook: Python standard library only.** No third-party dependencies — that is a core feature. Target Python 3.9+.
- **`pad.html` must stay ES5 + XMLHttpRequest** so it keeps working on iOS 10 Safari: no `let` / `const`, arrow functions, template strings, `fetch`, `async` / `await`, modules, CSS variables or CSS grid. Use `-webkit-` prefixes for flexbox. Keep the first load small (the test enforces < 50 KB).
- **A hook must never hang the agent.** Any failure path in `hook.py` / `trae_hook.py` must exit 0 with no output so the agent falls back to its own prompt. Keep each adapter's output format in its own file; the server stays agent-neutral (it only returns `allow` / `deny` / `stop` / `continue` / `inject`).
- **Never render hook or user text as HTML.** Use `textContent`, not `innerHTML`.
- Anything that changes behaviour needs a test in `test_sim.py`.
- **Documentation is bilingual.** If you change `README.md`, update `README.zh-CN.md` too (and vice versa). Keep code blocks, commands and config names identical; translate only prose. If you only speak one of the languages, say so in the PR and a maintainer will help.
- Code comments are partly in Chinese (the author's first language). English comments in new code are welcome.

## Running the tests

```bash
python3 test_sim.py
```

It takes about 30 seconds, needs no setup, and uses a temporary data directory and random ports — it never touches your real `~/.agentpad`.

## Trying a change by hand

```bash
AGENTPAD_PORT=18765 AGENTPAD_HOST=127.0.0.1 AGENTPAD_DATA_DIR=/tmp/agentpad-dev python3 server.py
```

Then open the printed address in a browser and feed it fake events:

```bash
AGENTPAD_URL=http://127.0.0.1:18765 AGENTPAD_TOKEN=<token printed above> python3 hook.py < event.json
```

## Reporting bugs

Please include: OS, Python version, Claude Code version, the device and browser showing the page, what you expected and what happened, and the relevant lines from `~/.agentpad/agentpad.log` (the log never contains the token, but double-check before pasting). For security problems, see [SECURITY.md](SECURITY.md) instead.
