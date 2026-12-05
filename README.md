# Doppler Agent Relay plugins

<img src="plugins/doppler-agent-relay/assets/relay.png" width="80" height="80" alt="Doppler Agent Relay icon">

One skill for Claude Code, Codex, and Antigravity. Once installed, an agent can discover it when a cloud job needs a subscription token. It runs the [relay script](https://github.com/Sageder/doppler-agent-relay/blob/aff668a56b34a073022b0b0b280c0c869670eff3/relay_auth.py) bundled at that exact revision. All three clients use the same file.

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

The consumer must accept the selected subscription credential. The host must already be running and configured in Doppler. [Host setup](https://github.com/Sageder/doppler-agent-relay#run-the-host-once)
