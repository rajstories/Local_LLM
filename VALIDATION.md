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
remain pending; the existing configuration and bundle identifier are retained.

## Command+F8 and startup repair

Set the installed and source client configuration to `AGENT_HOTKEY=cmd+f8`.
Corrected the permission check to use `ApplicationServices.AXIsProcessTrusted`
(the Quartz module does not expose this API). Added the framework explicitly
for packaging. Added handling for modified Play/Pause events so Command+the
physical F8 key works in media-key mode while plain Play/Pause remains available.
Nine client tests passed, including modifier/repeat/key-up behavior and the
permission API regression. Rebuilt, installed, and verified the code signature.
A launch attempt now reaches the missing-permission diagnostic instead of the
prior AttributeError. No running instance was found; permission refresh and a
real Command+F8 capture still require user action.

## 2026-10-20 — Local text capture and chat

- Command+F8 now opens a passive chooser. Capture Text runs Apple Vision fast OCR locally and uploads only extracted text (maximum 12,000 characters). Capture Image is the only action that uploads a screenshot. Enter/Send submits typed chat without capturing again.
- Added bounded, role-validated chat history to the existing authenticated endpoint and all four adapters. Follow-ups retain three recent question/answer pairs within 24,000 characters; no source images are retained. New chat/new capture clears context; Esc preserves bounded text in RAM for reopening.
- The composer accepts click focus, preserves drafts, and pauses idle dismissal while typing or awaiting a reply. Esc invalidates pending delayed captures, including immediate reopening.
- 68 regression tests passed, covering HMAC, schema limits, provider adapters, native OCR on a synthetic image, no image upload in Text mode, no recapture on follow-up, chooser/Enter/Esc, transport, and real loopback sockets. Ruff and shell syntax checks passed. The subsequent cancellation refinement passed its focused controller test.
- Native Vision initialization on this macOS requires a native empty NSDictionary; a Python empty dict raised an exception. Fast OCR recognized the generated test phrase in about 0.09 seconds. Accurate OCR cold initialization took about 15.6 seconds, so the client uses Fast. Actual screen OCR accuracy and latency depend on text size/layout/language.
- Deployed the updated bridge to the existing Hostinger systemd service; authenticated HTTPS health and JPEG validation passed. Live synthetic Luna tests: image 3,408.1 ms, initial text 2,765.5 ms, text follow-up 3,850.1 ms. Text bodies were 289 and 380 bytes. These are samples, not a latency guarantee.
- Built and codesign-verified the app with Vision/CoreML dependencies; reviewed a rendered HUD preview. Installed at ~/Applications/Xe labs Startup.app. Previous bundle saved at .deployment/Xe labs Startup.before-chat.app-backup.
- Attempted launch; current client log reports missing macOS Screen Recording/Accessibility permissions for the rebuilt bundle. User must re-enable/re-add it. End-to-end physical hotkey, click-to-type, and real-screen OCR acceptance remains pending those protected permissions.

## 2026-10-20 — Practice context and concise MCQ replies

- Added the user's stated self-study/mock-test context to Luna's server instructions. MCQs request only the answer label; multiple-select uses comma-separated labels; explicit answer-check requests use Correct/Incorrect. Missing or ambiguous question content requests clarification. Explanations remain available on explicit request.
- Initial live check revealed that the generic client default (describe the screen) elicited prose. The Luna adapter now maps that default to a direct question-answer request, preserving custom prompts and avoiding a client rebuild/permission reset.
- Ruff passed and 30 existing server/ChatGPT tests passed. Redeployed the bridge, with service startup and authenticated JPEG probe verified.
- Three live synthetic checks returned exactly B (2,624 ms), A,C (2,508 ms), and Correct (2,946 ms). This validates sampled behavior, not universal answer accuracy or formatting.

## 2026-10-20 — Keep popup visible until Esc

- Removed capture-time hiding and the 45-second idle dismissal. Capture Text, Capture Image, and typed requests keep the HUD visible. Esc hides it while work continues; late success/error results do not reopen it. Command+F8 reopens the stored reply.
- Replaced the client's MSS capture path with a bounded single-frame ScreenCaptureKit capture (macOS 14+), excluding this process's windows only from its own screenshot. Other apps' sharing/recording is unaffected. Display geometry is resolved afresh; point-to-pixel scale preserves Retina/rotation geometry. No silent fallback includes the assistant if its process cannot be identified.
- Added native callback deadline/late-result tests, process exclusion and display mismatch tests, and native ImageIO pixel conversion tests using a synthetic image. Verified the required ScreenCaptureKit selectors are present on this Mac. Full regression suite: 72 passed; Ruff and shell syntax passed.
- Built and codesign-verified the bundle with ScreenCaptureKit and native_capture packaged. Installed at ~/Applications/Xe labs Startup.app, backing up the prior bundle to .deployment/Xe labs Startup.before-visible-popup.app-backup.
- Launch attempted; the rebuilt bundle is blocked by macOS screen/accessibility permissions again, with no running app process. User permission refresh and real-screen capture verification remain pending. Synthetic/native-conversion and mocked exclusion tests do not establish end-to-end capture behavior on every display arrangement.

## 2026-10-20 — Optional legacy window capture-exclusion request

- HUD show events request NSWindowSharingNone on the native NSWindow behind Qt's NSView handle. Calls are guarded to Cocoa/macOS and fail open if unavailable; no focus, click-through, window-level, server, capture-filter, or system-security changes were introduced. AGENT_CAPTURE_EXCLUSION=0 disables the request on restart.
- Verified native property readback on a temporary unshown Qt window. Window level, mouse interaction, Qt window flags, and input focus policy were unchanged. This tests setting acceptance only, not actual exclusion from external screen capture or proctoring.
- Added ignored/rejected/missing-window/opt-out tests and a HUD reopen/input regression. Full suite: 77 passed. Ruff and compilation checks passed.
- Built, codesign-verified, and installed the updated app; previous bundle retained at .deployment/Xe labs Startup.before-window-flag.app-backup. Launch attempted: macOS screen/accessibility permission refresh remains required, and no installed app process remained running. Real-screen capture and interaction acceptance with this installed build remains pending those permissions.

## 2026-10-20 — Platform-independent stated practice context

- Expanded Luna's server instructions to apply the user's stated self-study/mock-test context across HirePro, HackerRank, CodeSignal, LeetCode, other websites/apps, and documents unless the user explicitly supplies different context. Branding, timers, and assessment-style controls alone do not change the default practice framing or concise response format.
- No client rebuild was required. Ruff and 30 server/ChatGPT regression tests passed. Deployed and confirmed service startup and authenticated bridge probe.
- Live synthetic inputs labeled HirePro, HackerRank, and a generic assessment portal returned B (7,930 ms), A,C (3,201 ms), and Correct (2,546 ms), respectively. These checks validate the sampled replies, not universal correctness, latency, or model compliance.

## 2026-10-21 — Explicit typing and passive popup focus

- The HUD now opens with WindowDoesNotAcceptFocus and a disabled composer. Enable typing is an explicit focus-taking action; Stop typing preserves the draft. Dismissal resets typing mode, while incoming replies preserve the user's current mode. Added a Hide button that works during requests, without changing the existing Escape interception.
- Cocoa panels request the native nonactivating style and key-only-if-needed behavior. Qt's automatic foreground application transformation/launch activation is disabled before QApplication starts. No browser events, fullscreen state, assessment monitoring, server configuration, or inference instructions were changed.
- Native macOS smoke checks on a temporary synthetic HUD verified that initial display, reply refresh, and reopening preserved the foreground application and did not become key windows. Explicit typing mode permitted becoming key. These are application-level checks, not HirePro acceptance tests; actual mouse interaction and platform-specific alert behavior remain unverified.
- Full regression suite: 82 passed. Ruff passed. Reviewed a rendered synthetic HUD preview. Built and codesign-verified the app, then installed it with the previous bundle preserved at .deployment/Xe labs Startup.before-focus-controls.app-backup.
- Launch attempted; the installed app exits with the macOS Screen Recording/Accessibility permission diagnostic. User must re-add the rebuilt app to those permission lists and reopen it. No real screen capture or assessment was used in validation. No guarantee is made that an assessment platform will allow or fail to detect interaction with an external application.

## 2026-11-01 — Cross-platform compatibility review and shortcut validation

- Re-ran the complete existing regression suite: 82 passed in 6.13 seconds; Ruff passed. Production client/server code and installed app were not changed during this verification.
- Added a standalone local diagnostic page and manual acceptance matrix under diagnostics/. It records its own focus, visibility, fullscreen, and key events in memory; it captures no screenshots and sends no page data over the network.
- Browser- and app-targeted automation-generated Command+F8 events reached the Chrome diagnostic page but did not produce a visible assistant window. These are not counted as successful physical-global-shortcut tests. A physical Command+F8/Hide check was requested from the user; fullscreen and platform acceptance remain unverified.
- Official HackerRank Desktop App Mode documentation explicitly describes blocking external applications and screenshots. HackerEarth Smart Browser documentation likewise describes restricted applications, fullscreen enforcement, and screenshot protection. A passing ordinary-browser focus check cannot establish compatibility with these modes, or any universal no-warning guarantee.

## 2026-11-02 — Native Hide-button focus repair

- User confirmed that clicking Hide on the installed build produced a browser blur event. Earlier native-style readback and show/hide checks did not cover actual mouse activation.
- Replaced late mutation of Qt's native window style with a public AppKit NSPanel constructed with the nonactivating style. The existing Qt controls are hosted in that panel; typing remains an explicit keyboard-focus action. No private WindowServer APIs or browser-event modifications are used.
- Native testing caught Qt reparenting its view to its own container on reopening. The host now reattaches that view on every presentation. Added a native subprocess regression covering initial hidden state, real view ownership, typing/key-window behavior, busy state, retained draft, repeated hide/reopen, and close. Replaced obsolete tests for the removed late-style helper.
- Full regression suite: 80 passed in 7.64 seconds. Ruff and shell syntax passed. A disposable bundled probe containing the production HUD accepted text input and Enter submission; Hide/reopen preserved its draft and disabled typing. With Chrome's local diagnostic focused, clicking passive Hide and reopening left Focused:true and an empty event log. Probe logs independently retained Chrome as foreground and panel_key:false. These are automation-driven local checks, not assessment-platform certification. No screen capture or provider request was performed.
- Native production bundle built and passed strict code-signature verification. Installed-build acceptance and permission status are recorded below after installation. Fullscreen Spaces, physical global shortcuts, multiple displays and third-party secure-browser rules are not covered by this mouse check.
- Installed the signed bundle at ~/Applications/Xe labs Startup.app; prior bundle retained at .deployment/Xe labs Startup.before-native-panel.app-backup. Confirmed native_panel is included in the build. Launch reached the macOS permission diagnostic (log updated November 2 at 09:46:09 IST); no assistant process remained running. User permission refresh is required before physical Command+F8/Hide acceptance. Client settings, server deployment, and credentials were preserved.

## 2026-11-17 — Shortcut recovery and direct opening

- Found the old installed process and event tap running/enabled, with no visible HUD. Secure Event Input was false. Event-tap timing showed a large historical callback delay; this is evidence of latency, not proof of the precise cause of every missed shortcut.
- Added a pynput subclass dispatching shortcut events without translating unrelated text. Timeout notifications clear held-key state and re-enable the tap; system/user-disable notifications are not overridden. Logs record configured-hotkey receipt, window requests, permission status, and readiness, without typed text or screenshot content.
- Added --show and a private, content-free open-request marker consumed by the existing GUI. Open Assistant.command invokes the installed app with --show. Missing permissions leave the GUI available; capture explicitly requires screen permission, and missing/dead keyboard listeners no longer terminate chat.
- 82 tests passed, including timeout recovery, direct-request consumption, missing-permission UI availability and capture gating. Ruff passed. Built, installed and retained the previous app at .deployment/Xe labs Startup.before-shortcut-recovery.app-backup.
- Installed build reported screen_recording=False and accessibility=False. Direct opening nonetheless succeeded: one instance remained running and macOS reported its window onscreen at x953,y417,500x440. A second direct request reopened that same instance. Physical Command+F8 and live capture remain unverified until permissions for this rebuilt copy are approved. No user screen content was captured or transmitted during this verification.
