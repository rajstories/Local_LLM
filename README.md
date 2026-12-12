# Screen Agent

An explicitly hotkey-triggered macOS screen assistant with an authenticated HTTPS
bridge. The hotkey opens a chooser; capture happens only after clicking Capture Text
or Capture Image. The chosen display is the display under the pointer when opening
the chooser. Text mode uses local Apple Vision OCR and sends only extracted text;
Image mode sends an in-memory JPEG to the configured vision provider. There is no continuous recording or disk screenshot cache.

**This installation uses your ChatGPT Plus connection.** See
[CHATGPT_SETUP.md](CHATGPT_SETUP.md) for browser sign-in, token renewal, and the
existing Hostinger Traefik deployment. Gemini and separately billed API adapters
remain optional alternatives.

The Luna adapter includes the user's stated self-study/mock-test context across
HirePro, HackerRank, CodeSignal, LeetCode, and other platforms or documents.
This is the default context unless the user explicitly supplies a different one.
MCQ replies default to the option label alone (multiple selections use comma-separated
labels). A request only to check a selected answer gets `Correct` or `Incorrect`.
Ask explicitly for an explanation when wanted. Missing or unreadable questions
get a short clarification instead of a guessed answer. These are model instructions,
not a guarantee of answer correctness or exact formatting.

## Deliverables, in requested order

1. `server.py`: FastAPI app, HMAC authentication, persistent replay protection,
   image validation threadpool, provider router, bounded concurrency and errors.
2. `screen-agent.service`: unprivileged systemd service listening on loopback.
3. `deploy_server.sh`: Ubuntu setup, TLS nginx proxy, UFW, service and smoke check.
4. `client.py`: single-worker capture pipeline, suppressed hotkey, nonactivating HUD.
5. `setup_mac.sh`: native windowless app build and optional login configuration.
6. `test_bridge.py`: actual HTTP/TLS socket and synthetic JPEG probe; optional inference.

`bridge.py` is required by the server, client and verifier. Dependency inputs are
in `requirements-*.txt`; deployment scripts install the hashed `*.lock` files.
`tests/` contains deterministic regression tests without paid API calls.

## Loop 1: protocol and security

Pydantic v2 `ScreenRequest` and `ScreenResponse` live in `bridge.py`. Requests have
`version=1`, a UUID `request_id`, `mode` (`analyze` or `probe`), `image_base64`,
`mime_type=image/jpeg`, actual compressed `width`/`height`, `prompt`, and
`max_output_tokens`. Responses contain `ok`, matching `request_id` where the
request parsed successfully, `text`, `error`, `message`, `retryable`, `provider`,
and `elapsed_ms`. Clients must check both HTTP status and `ok`.

Every request, including `/health`, requires these headers:

- `X-Agent-Timestamp`: Unix seconds; clocks must be synchronized within 60 seconds.
- `X-Agent-Nonce`: 16 random bytes encoded as 32 lowercase hex characters.
- `X-Agent-Content-SHA256`: lowercase SHA-256 hex digest of the exact wire body.
- `X-Agent-Signature`: `v1=` followed by a lowercase HMAC-SHA256 hex digest.

The signed ASCII message is six lines with no trailing newline:

```text
v1
METHOD
/exact/path
timestamp
nonce
body_sha256
```

The HMAC key is **32 decoded random bytes**, configured as a 64-character hex
`AGENT_SECRET`. This is a per-request authenticator in the requested header, not
a reusable static bearer string. Headers are checked before accepting a large
body; the body hash is then checked before atomically claiming the nonce in SQLite.
Nonce claims persist across restarts. Nonce storage is capped at 10,000 unexpired
entries and stores no images, prompts or inference outputs. Run one Uvicorn
worker; the single-process admission limit is intentionally global to this service.

TLS authenticates the server and encrypts traffic. HMAC alone does not encrypt.
The client always verifies TLS certificates, ignores proxy environment variables,
and does not follow redirects. HTTP is allowed only for explicitly enabled
loopback diagnostics; the desktop client requires HTTPS.

| Error | Typical HTTP status | Behavior |
| --- | --- | --- |
| `DEVICE_BUSY` | 429 / 503 | No queue; retry a fresh capture later |
| `TOKEN_LIMIT_EXCEEDED` | 422 | Request/output token or response size limit |
| `IMAGE_CORRUPTION` | 400 | Invalid, truncated or mismatched JPEG |
| `UPSTREAM_TIMEOUT` | 504 | Inference or request deadline exhausted |
| `UPSTREAM_UNAVAILABLE` | 502 | Unavailable model, provider error or empty output |
| `AUTH_FAILED` | 401 | Missing, invalid, expired or altered authentication |
| `REPLAY_DETECTED` | 409 | Previously accepted signed request |
| `PAYLOAD_TOO_LARGE` | 413 | Body exceeds 540 KiB |
| `INVALID_REQUEST` | 400 / 408 / 415 / 422 | Invalid protocol or incomplete upload |

Proxy failures may be ordinary non-JSON HTTP errors; the client handles those.
Health readiness validates configuration and nonce-store access, not provider
availability or billing. Probe mode validates a JPEG but never calls the model.

## Loop 2: Ubuntu deployment

Prerequisites: Ubuntu 24.04, a DNS hostname pointing to the VPS, an existing valid
TLS certificate/full chain and private key for that hostname, and SSH access.
The script uses the certificate paths directly, allowing renewal in place.
Configure the certificate manager's renewal hook to run `systemctl reload nginx`.
It does not obtain or renew certificates itself. The firewall script preserves
existing rules and adds rate limits for the detected SSH port(s) and TCP 443;
audit preexisting broad allow rules, which may take precedence over new limits.
The raw ASGI port 8765 binds only to loopback and is denied by UFW. Also allow
TCP 443 in any Hostinger panel firewall. Keep time synchronization enabled.

Create a private server dotenv file containing these values (dotenv syntax,
never shell-source it):

| Variable | Value |
| --- | --- |
