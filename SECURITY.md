# Security Policy

Agent Pad can approve or deny the tool calls of a coding agent, so security reports are taken seriously.

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Use GitHub's private reporting instead:
**Security → Report a vulnerability** on this repository
(<https://github.com/zchen2046/agent-pad/security/advisories/new>).

Include what you found, how to reproduce it, and the version/commit you tested. I will try to acknowledge reports within a week. This is a spare-time project, so there is no guaranteed fix time, but confirmed issues get priority.

## Supported versions

Only the latest commit on `main` is supported.

## Scope and known design limits

These are documented trade-offs, not vulnerabilities — see the *Security model* section of the [README](README.md):

- Traffic is plain HTTP (older iOS cannot do modern TLS), so the access token is visible to anyone who can sniff your network. Use only on a trusted LAN.
- The token and the private-address filter do not protect against a malicious device on the same LAN that can already read your traffic.

In scope, for example: authentication bypass, a request that approves something it should not (e.g. stale or forged IDs), token leakage into logs, bypass of the source-address filter, injection through hook payloads into the page, or ways to hang Claude Code through the hook.
