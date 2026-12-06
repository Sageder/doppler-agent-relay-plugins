#!/usr/bin/env python3
"""Fetch a subscription access token, or run the host that refreshes it."""
import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


PROVIDERS = {
    "codex": "OPENAI_OAUTH_JSON_1",
    "agy": "AGY_OAUTH_JSON_1",
    "claude": "ANTHROPIC_OAUTH_TOKEN_1",
    "claude-2": "ANTHROPIC_OAUTH_TOKEN_2",
}
DOPPLER = "https://api.doppler.com/v3/configs/config/"

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, token, body=None, timeout=40, *, read_json=True):
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    req = Request(url, headers=headers, data=None if body is None else json.dumps(body).encode())
    with build_opener(NoRedirect).open(req, timeout=timeout) as response:
        if read_json:
            return json.load(response)


def settings():
    """Return the relay host's URL and credential, or (None, None) when no host is configured."""
    token = os.environ.get("DOPPLER_TOKEN")
    if not token:
        raise RuntimeError("The host must supply DOPPLER_TOKEN at runtime.")
    endpoint = DOPPLER + "secrets/download"
    names = "AGENT_BROKER_URL,AGENT_BROKER_TOKEN,DOPPLER_PROJECT,DOPPLER_CONFIG"
    config = request(endpoint + "?format=json&secrets=" + names, token)
    for key in ("DOPPLER_PROJECT", "DOPPLER_CONFIG"):
        if config.get(key):
            os.environ.setdefault(key, config[key])
    if not config.get("AGENT_BROKER_URL"):
        return None, None
    url = config["AGENT_BROKER_URL"].rstrip("/")
    address = urlsplit(url)
    if address.scheme != "https" or not address.hostname or address.username or address.password or address.query or address.fragment:
        raise RuntimeError("AGENT_BROKER_URL must be an HTTPS endpoint.")
    return url, config["AGENT_BROKER_TOKEN"]


def fetch(provider, login=False):
    url, credential = settings()
    if url is None:
        return local(provider, login)
    body = {"provider": provider, "login": True} if login else {"provider": provider}
    result = request(url + "/token", credential, body, timeout=120)
    if login:
        value = result.get("login")
        if not isinstance(value, str) or not valid(provider, value, consumer=True):
            raise RuntimeError("The relay host did not return a login. Update the host to this version.")
        return value
    value = result["access_token"]
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        raise RuntimeError("The relay returned an invalid access token.")
    return value


def local(provider, login=False):
    """No relay host: refresh here when needed and write the rotated login back to Doppler."""
    for key in ("DOPPLER_PROJECT", "DOPPLER_CONFIG"):
        if not os.environ.get(key):
            raise RuntimeError("Missing " + key)
    os.umask(0o077)
    default = Path.home() / ".local/state/doppler-agent-relay"
    state = Path(os.environ.get("AGENT_STATE_DIR") or default).resolve()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Relay(state, probe_write=True).token(provider, login)


def consumer_login(raw):
    """The Codex login without its refresh token, so the consumer can never rotate the grant.

    last_refresh is reset so Codex does not try an early refresh it cannot complete.
    """
    obj = json.loads(raw)
    obj["tokens"]["refresh_token"] = ""
    obj["last_refresh"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return json.dumps(obj)


def doppler(name, value=None):
    scope = {"project": os.environ["DOPPLER_PROJECT"], "config": os.environ["DOPPLER_CONFIG"]}
    token = os.environ["DOPPLER_TOKEN"]
    if value is None:
        query = urlencode(dict(scope, name=name))
        return request(DOPPLER + "secret?" + query, token, timeout=15)["value"]["raw"]
    request(DOPPLER + "secrets", token, dict(scope, secrets={name: value}), timeout=15, read_json=False)


def valid(provider, raw, consumer=False):
    if not isinstance(raw, str) or len(raw) > 128_000:
        return False
    try:
        obj = json.loads(raw)
    except ValueError:
        return False
    if not isinstance(obj, dict):
        return False
    if provider == "codex":
        token = obj.get("tokens")
        needed = ("access_token", "id_token") if consumer else ("access_token", "refresh_token", "id_token")
        return (obj.get("auth_mode") in (None, "chatgpt") and
                isinstance(token, dict) and all(isinstance(token.get(k), str) and token[k]
                for k in needed))
    token = obj.get("token", obj)
    return isinstance(token, dict) and isinstance(token.get("refresh_token"), str) and bool(token["refresh_token"])


def fingerprint(raw):
    canonical = json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class RelayError(RuntimeError):
    """Operator-facing error that contains no credential data."""


class RefreshUnavailable(RelayError):
    """The native client has not been started and the grant is unchanged."""


def access_token(provider, raw):
    """Use expiry only to schedule refresh. The provider validates the token."""
    obj = json.loads(raw)
    fields = obj["tokens"] if provider == "codex" else obj.get("token", obj)
    token = fields.get("access_token")
    if not isinstance(token, str) or not token or any(char.isspace() for char in token):
        return None
    try:
        if provider == "agy" and fields.get("expiry"):
            stamp = re.sub(r"(\.\d{6})\d+", r"\1", fields["expiry"])
            expiry = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                return None
            expires = expiry.timestamp()
        elif provider == "agy" and "expiry_date" in fields:
            expires = float(fields["expiry_date"]) / 1000
        else:
            body = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            expires = float(claims["exp"])
        return token if math.isfinite(expires) and expires > time.time() + 60 else None
    except (AttributeError, IndexError, KeyError, ValueError, TypeError, OverflowError, OSError):
        return None


async def codex_refresh(env):
    proc = await asyncio.create_subprocess_exec(
        "codex", "-c", 'cli_auth_credentials_store="file"', "app-server", "--listen", "stdio://",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env=env,
    )

    async def send(message):
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        await proc.stdin.drain()

    async def rpc(number, method, params):
        await send({"id": number, "method": method, "params": params})
        while line := await proc.stdout.readline():
            reply = json.loads(line)
            if reply.get("id") == number:
                if "error" in reply or "result" not in reply:
                    break
                return reply["result"]
        raise RuntimeError("Codex could not refresh its managed login.")

    async def exchange():
        await rpc(1, "initialize", {"clientInfo": {"name": "doppler-agent-relay", "version": "1"}})
        await send({"method": "initialized", "params": {}})
        account = await rpc(2, "account/read", {"refreshToken": True})
        if (account.get("account") or {}).get("type") != "chatgpt":
            raise RuntimeError("Codex requires a managed ChatGPT login.")

    try:
        await asyncio.wait_for(exchange(), 25)
    finally:
        proc.stdin.close()
        if proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()


def agy_refresh(path):
    def run(args, data=None, capture=False):
        return subprocess.run(args, input=data, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=15, check=True).stdout
    initial = path.read_bytes()
    run(["gnome-keyring-daemon", "--unlock"], secrets.token_urlsafe(32).encode())
    run(["gnome-keyring-daemon", "--start", "--components=secrets"])
    attrs = ["service", "gemini", "username", "antigravity"]
    run(["secret-tool", "store", "--label=Antigravity", *attrs], initial)
    # Quota lookup may fail after rotation. Still capture what the native
    # keyring persisted and let the coordinator check its expiry.
    subprocess.run(["agy", "usage", "--json"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=25)
    ring = run(["secret-tool", "lookup", *attrs], capture=True)
    file = path.read_bytes()
    old, on_disk, in_ring = map(json.loads, (initial, file, ring))
    if on_disk != old and in_ring != old and on_disk != in_ring:
        raise RuntimeError("Antigravity returned conflicting credential updates.")
    if in_ring != old:
        path.write_bytes(ring)


def refresh(provider, raw, directory):
    required = ["codex"] if provider == "codex" else ["agy", "dbus-run-session", "gnome-keyring-daemon", "secret-tool"]
    if any(not shutil.which(tool) for tool in required) or (provider == "agy" and sys.platform != "linux"):
        raise RefreshUnavailable("Install the native refresh dependencies on the coordinator.")
    # Only the staged login and native CLI participate in the refresh.
    env = {k: v for k, v in os.environ.items() if k in (
        "PATH", "LANG", "LC_ALL", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
        "https_proxy", "http_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR",
        "NODE_EXTRA_CA_CERTS", "CODEX_CA_CERTIFICATE")}
    env["HOME"] = str(directory)
    if provider == "codex":
        path = directory / "auth.json"
        path.write_text(raw)
        env["CODEX_HOME"] = str(directory)
        asyncio.run(codex_refresh(env))
    else:
        runtime = directory / "run"
        runtime.mkdir(mode=0o700)
        env["XDG_RUNTIME_DIR"] = str(runtime)
        path = directory / ".gemini/antigravity-cli/antigravity-oauth-token"
        path.parent.mkdir(parents=True)
        path.write_text(raw)
        subprocess.run(["dbus-run-session", "--", sys.executable, __file__, "_agy", str(path)],
                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=75, check=True)
    return path.read_text()


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Relay:
    def __init__(self, state, probe_write=False):
        self.state = state
        self.probe_write = probe_write
        self.locks = {provider: threading.Lock() for provider in PROVIDERS}

    def token(self, provider, login=False):
        """The provider's access token, or with login=True the Codex login without its refresh token."""
        name = PROVIDERS[provider]
        with self.locks[provider]:
            raw = doppler(name)
            if provider.startswith("claude"):
                if not isinstance(raw, str) or not raw or any(c.isspace() for c in raw):
                    raise RelayError("Invalid Claude setup token in Doppler.")
                return raw
            return self.oauth_token(provider, name, raw, login)

    def oauth_token(self, provider, name, raw, login=False):
        if not valid(provider, raw):
            raise RelayError("Invalid OAuth JSON in Doppler.")
        staging = self.state / provider
        pending = self.state / (provider + ".pending")
        if not pending.exists():
            if staging.exists():
                raise RelayError(f"Interrupted {provider} refresh. See README recovery instructions.")
            token = access_token(provider, raw)
            if token:
                return consumer_login(raw) if login else token
            if self.probe_write:
                # Refreshing rotates the grant, so prove the write-back will work first.
                try:
                    doppler("AGENT_RELAY_REFRESH_ATTEMPT", datetime.now().astimezone().isoformat())
                except HTTPError as exc:
                    raise RelayError(f"DOPPLER_TOKEN cannot write to Doppler (HTTP {exc.code}). "
                                     "Use a read/write token or a relay host.") from None
            staging.mkdir(mode=0o700)
            sync_directory(self.state)
            try:
                updated = refresh(provider, raw, staging)
            except RefreshUnavailable:
                staging.rmdir()
                raise
            if not valid(provider, updated):
                raise RelayError(f"Invalid login after {provider} refresh. Inspect the recovery directory.")
            # Record the rotated grant before attempting the network write.
            temp = staging / "pending.tmp"
            with temp.open("x") as out:
                json.dump({"before": fingerprint(raw), "after": updated}, out)
                out.flush()
                os.fsync(out.fileno())
            temp.replace(pending)
            sync_directory(self.state)
            raw = doppler(name)

        record = json.loads(pending.read_text())
        updated = record["after"]
        current = fingerprint(raw)
        if current != fingerprint(updated):
            if current != record["before"]:
                raise RelayError(f"{name} changed during refresh. Inspect the recovery directory.")
            doppler(name, updated)
        if staging.exists():
            shutil.rmtree(staging)
        pending.unlink()
        sync_directory(self.state)
        token = access_token(provider, updated)
        if not token:
            raise RelayError(f"{provider} returned an expired or unreadable access token.")
        return consumer_login(updated) if login else token


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.connection.settimeout(30)
        if self.path != "/token":
            return self.reply(404, {"error": "Unknown endpoint."})
        supplied = self.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(supplied, self.server.authorization):
            return self.reply(401, {"error": "Unauthorized."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            provider, login = body["provider"], body.get("login") is True
            if not isinstance(provider, str) or provider not in PROVIDERS or (login and provider != "codex"):
                raise ValueError
        except (ValueError, TypeError, KeyError, OSError):
            return self.reply(400, {"error": "Expected a supported provider."})
        try:
            token = self.server.relay.token(provider, login)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
            detail = str(exc) if isinstance(exc, RelayError) else type(exc).__name__
            print(f"{provider} token request failed ({detail}).", file=sys.stderr)
            return self.reply(503, {"error": "Token unavailable. Check the relay host and its state directory."})
        self.reply(200, {"login": token} if login else {"access_token": token})


def serve():
    for key in ("DOPPLER_PROJECT", "DOPPLER_CONFIG", "DOPPLER_TOKEN", "AGENT_BROKER_TOKEN", "AGENT_STATE_DIR"):
        if not os.environ.get(key):
            raise RuntimeError("Missing " + key)
    secret = os.environ["AGENT_BROKER_TOKEN"]
    if len(secret) < 32 or not secret.isascii() or any(c.isspace() for c in secret):
        raise RuntimeError("Set AGENT_BROKER_TOKEN to a random ASCII token of at least 32 characters.")
    os.umask(0o077)
    state = Path(os.environ["AGENT_STATE_DIR"]).resolve()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1", int(os.getenv("PORT", "8178"))), Handler) as server:
        server.authorization = ("Bearer " + secret).encode()
        server.relay = Relay(state)
        server.serve_forever()


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "_agy":
        agy_refresh(Path(sys.argv[2]))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=[*PROVIDERS, "codex-login", "serve"])
    command = parser.parse_args().command
    if command == "serve":
        serve()
    elif command == "codex-login":
        print(fetch("codex", login=True))
    else:
        print(fetch(command))


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        sys.exit(f"Request failed (HTTP {exc.code}).")
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (URLError, OSError, ValueError, KeyError, TypeError):
        sys.exit("Could not complete the relay operation. Check configuration and connectivity.")
