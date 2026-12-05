---
name: subscription-token
description: Use when a cloud job needs a Claude Code, Codex, or Antigravity subscription token from Doppler.
---

Choose `codex`, `agy`, `claude`, or `claude-2` for the requested account. Resolve `scripts/relay_auth.py` relative to this SKILL.md. With the worker’s `DOPPLER_TOKEN` in the environment, capture the token in the same shell that passes it to the intended consumer:

```sh
token=$(python3 "/absolute/path/to/this/skill/scripts/relay_auth.py" codex) || exit 1
```

Substitute the installed path and provider. Keep the value out of chat, logs, and traced shell commands. The relay handles refresh and Doppler write-back.
