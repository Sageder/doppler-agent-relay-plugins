---
name: subscription-token
description: Use when a cloud job needs a Claude Code, Codex, or Antigravity subscription token from Doppler.
---

Choose `codex`, `agy`, `claude`, or `claude-2` for the requested account. Resolve `scripts/relay_auth.py` relative to this SKILL.md. With the worker’s `DOPPLER_TOKEN` in the environment, capture the token in the same shell that passes it to the intended consumer:

```sh
token=$(python3 "/absolute/path/to/this/skill/scripts/relay_auth.py" agy) || exit 1
```

Substitute the installed path and provider. Keep the value out of chat, logs, and traced shell commands.

For the Codex CLI, use `codex-login` instead. It prints the Codex login without its refresh token, so the worker can never rotate the grant. Codex rejects a bare access token.

```sh
umask 077; login=$(python3 "/absolute/path/to/this/skill/scripts/relay_auth.py" codex-login) || exit 1
mkdir -p "${CODEX_HOME:-$HOME/.codex}" && printf '%s\n' "$login" > "${CODEX_HOME:-$HOME/.codex}/auth.json"
```

Never read the `*_OAUTH_*` secrets from Doppler yourself or write an `auth.json` from them by hand.

The script handles refresh and Doppler write-back in one of two ways:

- **Relay host:** when Doppler holds `AGENT_BROKER_URL` and `AGENT_BROKER_TOKEN`, the script asks that host, which refreshes and writes back.
- **Local:** with no relay host, the script refreshes here when the access token has expired and writes the rotated login back to Doppler. This needs a read/write `DOPPLER_TOKEN` (checked before any refresh) and the provider's CLI on `PATH`. Run one worker at a time in this mode: two workers refreshing at once can invalidate the login.

If the script fails, report its message and stop. Do not work around it.
