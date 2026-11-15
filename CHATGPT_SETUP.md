# Use your ChatGPT plan

Screen Agent supports OpenAI's documented **Sign in with ChatGPT** flow.
This uses the signed-in account's available plan allowance and app limits.
No Gemini key or separately billed OpenAI API key is needed.
It does not read your ChatGPT conversations or Hermes credentials.

## Connect

With the server requirements installed:

```sh
.venv/bin/python chatgpt_auth.py login
.venv/bin/python chatgpt_auth.py models
```

The browser asks you to authorize **Screen Agent**. The local callback verifies
state, PKCE, the OpenAI ID-token signature, issuer, audience, expiry, and nonce.
Credentials are stored atomically with mode `0600` under ignored `.deployment/`.
Use a different `--credentials` path to register another account without
overwriting an existing account.

Select an image-capable model returned for your account. Server configuration:

```ini
VISION_PROVIDER=chatgpt
VISION_MODEL=gpt-6-luna
CHATGPT_REASONING_EFFORT=low
CHATGPT_CREDENTIALS_FILE=/var/lib/screen-agent/chatgpt.json
```

Keep the existing `AGENT_SECRET`. It authenticates your Mac to your server and
is independent of your ChatGPT subscription.

## Hostinger with existing Traefik

The `--proxy traefik` mode requires the existing Hostinger Traefik container in
host network mode, with Docker discovery and its `letsencrypt` resolver enabled.
It adds a small, network-isolated container holding routing labels. The actual
ASGI service still runs as `agentrunner` under systemd on `127.0.0.1:8765`.
The existing proxy is not restarted. Route-specific rate and in-flight limits
apply; existing shared-server firewall policy is preserved.

First deployment from this Mac:
