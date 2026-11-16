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

```sh
./deploy_server.sh srv1853297.hstgr.cloud - - .env \
  --proxy traefik \
  --ssh-key .deployment/hostinger_ed25519 \
  --chatgpt-credentials .deployment/chatgpt.json
```

The VM gets its own stable host ID. Credential transfer uses SSH. After successful
deployment, the installer removes local tokens while retaining the account
registration. The VM alone owns token refreshes. For later code deployments, omit
`--chatgpt-credentials`, preserving the VM's latest rotating token. An existing
remote credential file is never overwritten automatically.

To reconnect a revoked session, stop Screen Agent on the VM, authorize this app
again locally using its saved registration, and replace the remote credentials
over SSH while preserving the VM host ID. Then restart the service.
Disconnecting Screen Agent in ChatGPT Settings revokes its plan access.

```sh
.venv/bin/python test_bridge.py \
  --env .env.client \
  --remote-url https://srv1853297.hstgr.cloud \
  --live
```

## Behavior and limits

- Only a completed Responses stream counts as success. Interrupted, incomplete,
  revoked, rate-limited, and malformed responses produce explicit bridge errors.
- A plan/app limit pauses calls for at least 60 seconds; it does not silently
  switch to paid API billing. Check [ChatGPT usage](https://chatgpt.com/settings/usage).
- Screenshots go to your VPS and then OpenAI only on the configured hotkey.
- ChatGPT plan inference currently rejects `max_output_tokens`. The requested
  answer length is advisory in the prompt; enforced limits are 24,000 output
  characters, 1 MB of stream data, and the bridge's bounded execution deadline.
- A sub-two-second inference response is a measured target, not a guarantee.
  Use `--max-latency-ms 2000` to fail the smoke test if it is exceeded.

Implementation references:
[registration](https://developers.openai.com/siwc/token-sharing-open-source/sign-in),
[inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference),
[VMs](https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms),
[limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations).
