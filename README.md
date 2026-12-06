# Doppler Agent Relay plugins

<img src="plugins/doppler-agent-relay/assets/relay.png" width="80" height="80" alt="Doppler Agent Relay icon">

One skill for Claude Code, Codex, and Antigravity. Once installed, an agent can discover it when a cloud job needs a subscription token. It runs the [relay script](https://github.com/Sageder/doppler-agent-relay/blob/aff668a56b34a073022b0b0b280c0c869670eff3/relay_auth.py) bundled from that revision, plus a local mode that needs no relay host and a `codex-login` command. All three clients use the same file.

## Install

Use the commands for your client on each worker image or in its provisioning step. The installer needs access to this private GitHub repository.

**Claude Code**

```sh
claude plugin marketplace add Sageder/doppler-agent-relay-plugins
claude plugin install doppler-agent-relay@sageder-relay
```

**Codex**

```sh
codex plugin marketplace add Sageder/doppler-agent-relay-plugins
codex plugin add doppler-agent-relay@sageder-relay
```

**Antigravity**

```sh
gh repo clone Sageder/doppler-agent-relay-plugins
agy plugin install ./doppler-agent-relay-plugins/plugins/doppler-agent-relay
```

## Use

Start a new agent session with Python 3.9+ and a worker-scoped `DOPPLER_TOKEN`. For example, ask “Use the relay to authenticate this job with my second Claude account.” The skill supports `claude`, `claude-2`, `codex`, and `agy`.

The consumer must accept the selected subscription credential. For Codex, write the output of `relay_auth.py codex-login` to `~/.codex/auth.json`: it is the Codex login with the refresh token removed, so the worker cannot rotate the grant. Codex rejects a bare access token.

The script works in one of two modes:

- **Relay host:** when Doppler holds `AGENT_BROKER_URL` and `AGENT_BROKER_TOKEN`, workers ask the host, which refreshes and writes back. [Host setup](https://github.com/Sageder/doppler-agent-relay#run-the-host-once). A host must run this version to serve `codex-login`.
- **Local:** with no relay host configured, the worker refreshes an expired login itself and writes the rotated login back to Doppler. It needs a read/write `DOPPLER_TOKEN`, which it checks by writing `AGENT_RELAY_REFRESH_ATTEMPT` before any refresh, and the provider's CLI on `PATH`. Run one worker at a time: two workers refreshing at once can invalidate the login. Interrupted refreshes are recorded under `AGENT_STATE_DIR` (default `~/.local/state/doppler-agent-relay`).
