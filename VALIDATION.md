# Validation record — October 20, 2026

Executed on macOS arm64 with CPython 3.12.13 and the Ubuntu 24.04 Hostinger VPS.
Real provider requests used only synthetic 1×1 JPEG images. The user's desktop
has not been captured by this verification.

## Automated checks

- Full regression suite after ChatGPT integration: **48 passed in 3.59 seconds**.
- Subsequent low-reasoning update: **36 targeted tests passed**.
- Subsequent credential-handoff addition: **7 deployment tests passed** (one new).
- Ruff lint and shell syntax checks passed.
- Real Uvicorn HTTP/TLS subprocess tests passed, including rejection of an
  untrusted certificate and successful authenticated JPEG upload.
- Native arm64 PyInstaller build and ad-hoc signature verification passed.
  The bundle has `LSUIElement=true`, `NSHighResolutionCapable=true`, and ID
  `com.screenagent.desktop`.
- Installed app: `/Users/lxdia/Applications/ScreenAgent.app`. Private client
  configuration: `~/Library/Application Support/ScreenAgent/.env`.
- A launch attempt through the desktop automation tool timed out. App startup
  and TCC permission acceptance remain unconfirmed.

Tests cover HMAC authentication, tampering/replay/expiry, malformed images and
size limits, bounded concurrency, provider failures, retry delays, transport
buffer release and no replay after partial upload, deadlines, provider payloads,
compression, DPI geometry, focus flags, hotkey repeats, and Escape handling.
ChatGPT tests cover OAuth state, duplicate parameters, account mismatch, JWT
signature/audience/issuer/nonce/expiry, private credential storage, serialized
refresh and rotation, revocation, missing plan scope, fragmented SSE,
completion-only success, plan limits, credential-origin restrictions, isolated
Traefik routing, and removal of local tokens after handoff.

## Live deployment

- Browser OAuth completed and ID-token verification succeeded.
- The account's model catalog confirmed `gpt-6-luna` accepts images and supports
  low reasoning effort. The deployed adapter uses that setting.
- Public authenticated HTTPS health, JPEG validation, and live inference returned
  HTTP 200 at `https://srv1853297.hstgr.cloud`.
- Existing Traefik handled TLS certificate issuance. Tests used normal certificate
  verification, without an insecure override or custom trust bypass.
- `screen-agent.service` is active/running as `agentrunner`; zero automatic
  restarts were observed. It listens only on `127.0.0.1:8765`.
- Existing Hermes, Vera, and Traefik containers retained their prior uptimes.
- VM OAuth files are mode 600 owned by `agentrunner`. Server dotenv is root-owned
  mode 640 for the service group. The VM has its own persistent host ID.
- Local access, refresh, and ID tokens were removed after successful VM inference.
  Account registration remains available for future reauthorization.
- Traefik route rate/in-flight limits are configured. Shared-server UFW policy
  remains unchanged (inactive); UFW rate limiting is not enabled.

| Public HTTPS sample | Round trip | Server processing |
| --- | ---: | ---: |
| Initial JPEG probe | 294.6 ms | 3.1 ms |
| Initial ChatGPT inference, default reasoning | 7350.2 ms | 6868.6 ms |
| JPEG probe after update | 227.5 ms | 3.0 ms |
| ChatGPT inference, low reasoning | 4451.5 ms | 4172.0 ms |

The explicit `--max-latency-ms 2000` run **failed its latency threshold** despite
successful HTTP 200 inference. These are individual samples, not sustained-load
benchmarks or a guarantee of the same improvement on other screenshots.

## Still requires acceptance

- User-granted macOS permissions and actual hotkey/HUD test, including sound,
  focus behavior, scrolling, Escape, idle dismissal, fullscreen Spaces, mixed-DPI,
  rotated displays, and monitor hotplug.
- Intel build; only Apple Silicon was built here.
- Automatic certificate renewal and long-lived OAuth refresh in production.
  Refresh has deterministic test coverage; the live token was not forcibly expired.
- Representative screenshot latency, GUI frame rate, and sustained RAM behavior.
  Python reference release is not secure zeroization or guaranteed immediate
  return of allocator pages to the OS.

The server-side live path is verified. Full desktop acceptance remains pending.

## App rename follow-up

Renamed the macOS app, bundle display name, executable, and HUD to **Xe labs
Startup**. Rebuilt and installed `/Users/lxdia/Applications/Xe labs Startup.app`;
verified all three bundle name fields, executable existence, LSUIElement, and
`codesign --verify --deep --strict`. Shell syntax and Python lint passed.
The previous installation was moved to an ignored private backup. No running
instance was observed during replacement. Actual launch/TCC and HUD acceptance
