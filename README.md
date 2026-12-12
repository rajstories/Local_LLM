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
| `AGENT_SECRET` | Required 64 hex characters; generate using `python3 -c 'import secrets; print(secrets.token_hex(32))'` |
| `VISION_PROVIDER` | `chatgpt`, `gemini`, `openai`, or `ollama` |
| `CHATGPT_CREDENTIALS_FILE` | Private Screen Agent OAuth record for `chatgpt`; see `CHATGPT_SETUP.md` |
| `VISION_MODEL` | An available vision model ID; required for OpenAI-compatible/Ollama |
| `GEMINI_API_KEY` | Required for Gemini |
| `OPENAI_API_KEY` | Required for OpenAI-compatible; ignored for Gemini |
| `OLLAMA_API_KEY` | Optional, only for an authenticated Ollama endpoint |
| `VISION_BASE_URL` | OpenAI-compatible base including `/v1`, or Ollama origin; HTTPS except loopback |
| `MAX_CONCURRENCY` | Default `2`, allowed 1–8; use 1 for constrained Ollama |
| `UPSTREAM_TIMEOUT_SECONDS` | Default `6`, allowed 0.1–6 |
| `OPENAI_TOKEN_PARAMETER` | Default `max_completion_tokens`; `max_tokens` for compatible servers that require it |

The Gemini default is `gemini-2.5-flash`; set `VISION_MODEL=gemini-2.5-flash-lite`
to select the alternative. Google currently lists neither with a shutdown date,
but restricts 2.5 access to projects that have used those models previously.
Confirm project access with `--live`. There is no automatic substitution that could change costs or send a screen
to another provider. Provider failures fall through to a structured error for
the HUD. Ollama must already be running with a vision-capable model installed;
the bridge does not download model weights. CPU inference on this VPS can exceed
the short deadline, particularly during cold loading.

With the four paths/values set in your shell, run:

```bash
chmod 600 "$SERVER_ENV_FILE"
sudo ./deploy_server.sh "$DOMAIN" "$TLS_FULLCHAIN" "$TLS_PRIVATE_KEY" "$SERVER_ENV_FILE"
```

From a Mac, the same script delegates to `deploy_remote.py`, transfers only the
server files and your private server dotenv file over SSH, runs the installer on
the VPS, and prints bounded service status and recent logs:

```bash
./deploy_server.sh "$DOMAIN" "$REMOTE_TLS_FULLCHAIN" "$REMOTE_TLS_PRIVATE_KEY" "$SERVER_ENV_FILE" \
  --target root@200.141.3.170 --ssh-key "$SSH_KEY_PATH"
```

Certificate paths in this command are on the VPS; the dotenv file and SSH key
are local. Omit `--ssh-key` to use your authorized default SSH identity/agent.
The SSH host must already be trusted in `known_hosts`. With no positional
arguments, it uses `DOMAIN`, `TLS_FULLCHAIN`, `TLS_PRIVATE_KEY` and
`SERVER_ENV_FILE` from the shell environment, and otherwise reports missing
configuration. It does not ask for or store SSH passwords.

The installer copies code into `/opt/screen-agent`, secrets into
`/etc/screen-agent/.env` (root:agentrunner, 0640), and creates
`/var/lib/screen-agent` through systemd. Code remains root-owned. It uses
`agentrunner`, restart throttling, a 2 GiB memory limit, read-only system access,
no Linux capabilities, no core dumps, and limited file descriptors/tasks.

Inspect with `systemctl status screen-agent` and `journalctl -u screen-agent`.
Application/access logs omit screenshots, prompts, secrets and provider bodies.
The public proxy buffers neither uploads nor responses; screenshot uploads are
not spooled to disk by nginx. Protect the VPS swap/backups according to your own
data retention requirements.

## Loop 3: macOS installation and operation

Use Python 3.12+ on the target Mac architecture. Create a private client dotenv
file with `AGENT_URL` (the HTTPS origin), the matching `AGENT_SECRET`, and
optionally `AGENT_HOTKEY` (default `cmd+f8`) and `AGENT_PROMPT`. Do not copy provider
API keys to the Mac. Hotkeys support F1–F20 optionally prefixed with any of
`ctrl+`, `alt+`, `shift+`, `cmd+`; for example `ctrl+alt+f8`.

```bash
chmod 600 "$CLIENT_ENV_FILE"
./setup_mac.sh "$CLIENT_ENV_FILE" --autostart
```

Omit `--autostart` to launch manually. The script builds an app with
`LSUIElement=true`, high-DPI support, and a stable bundle identifier. It installs
to `~/Applications/Xe labs Startup.app`; configuration lives in
`~/Library/Application Support/ScreenAgent/.env` (0600). `CODESIGN_IDENTITY` can
select a Developer ID certificate; otherwise the local build is ad-hoc signed.
Rebuilding/ad-hoc signing can require granting permissions again.

In **System Settings → Privacy & Security**, manually add/enable Xe labs Startup.app
under Screen Recording (called Screen & System Audio Recording on some macOS
versions), Device Control and Data Access (Accessibility on older macOS), and
Input Monitoring if requested. Only screen access
is used; the app never captures audio. macOS will not let an installer silently
grant these permissions. Relaunch after granting them.

Use `open -g "$HOME/Applications/Xe labs Startup.app"` to start. If using the optional
login agent, its plist takes effect next login; the installer prints the command
to load it immediately. Stop in Activity Monitor or with `pkill -x "Xe labs Startup"`.
To disable login launch, unload its plist with `launchctl bootout` and remove it.
Missing permissions produce a bounded diagnostic log and exit rather than a
prompt/audio notification. A file lock prevents duplicate instances.

Press Command+F8. The F8 binding accepts both function-key events and the
Play/Pause media-key event with the configured modifiers; plain Play/Pause
remains unchanged with the default Command+F8 configuration. Global hotkeys may be
unavailable during macOS Secure Input. No sound API or notification API is used.

Click Capture Text to read the screen locally, or Capture Image to send a JPEG.
The HUD stays visible during capture and inference. Apple ScreenCaptureKit
(macOS 14+) captures the chosen display while excluding this process’s windows
from its own screenshot. This does not exclude the HUD from other apps’ screen
sharing or recording. A new capture starts a new conversation. Image encoding uses the returned
pixel dimensions and preserves aspect ratio; Qt positions the HUD using logical
available geometry. If monitor geometry cannot be matched safely, the capture
fails explicitly instead of cropping an arbitrary monitor. Rotation, hotplug,
mixed Retina/non-Retina scales, fullscreen Spaces and multiple displays need
acceptance testing on the intended Mac.

The HUD also requests the legacy macOS `NSWindowSharingNone` flag on its own
window when shown. This is only a compatibility hint: macOS accepting the value
does not establish that another app's recording excludes the window. Unsupported
