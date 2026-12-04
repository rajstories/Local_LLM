# Local focus diagnostic

This page is for ordinary app interaction testing outside an assessment. It is
not a reproduction of HirePro, HackerRank, or HackerEarth monitoring and cannot
certify compatibility with their browser or desktop modes.

Serve only this directory, never the project root containing private dotenv files:

```bash
cd /Users/lxdia/Documents/ChatGPT/Local_LLM
.venv/bin/python -m http.server --bind 127.0.0.1 --directory diagnostics 50534
```

Open `http://127.0.0.1:50534/focus_check.html` in a normal browser tab. The page
stores a bounded event log only in memory, with no network uploads, screenshots,
or question content. Stop the local server with Ctrl+C when finished.

Use physical keyboard input. The automation-generated shortcut reached Chrome
without opening the assistant during the November 1 check, so that result does
not validate the global listener. Browser automation/debugger attachment can also
affect the test environment; repeat manually without it for acceptance testing.

## Manual acceptance matrix

Start each case with the diagnostic page active and clear the event log. Record
the observed result; do not assume every item passes because unit tests passed.

| Case | Expected ordinary app behavior | Status on November 2 |
|---|---|---|
| Physical Command+F8 | Opens chooser; no capture until explicitly selected | Awaiting user check |
| Repeated physical Command+F8 | No duplicate windows or queued captures | Not physically verified |
| Click Hide | Closes popup without using Escape | Prior installed build: user observed blur. New native-host probe: Chrome stayed focused with no browser events; installed-build physical check pending |
| Enter page fullscreen, then open/hide popup | Record focus, visibility, fullscreen changes and whether popup appears | Not verified |
| Escape with popup visible | Dismisses popup; record browser behavior | Not physically verified |
| Escape with popup hidden | Ordinary browser behavior; may exit fullscreen | Not physically verified |
| Enable typing | Explicitly takes keyboard focus; browser focus loss is expected | Native probe accepted text and Enter submission; app test passed |
| Stop typing, hide, reopen | Draft retained; reopened composer disabled | Automated app checks passed |
| Capture Text/Image while request is active | No duplicate worker; popup remains visible | Automated app checks passed |
| Hide while inference runs; response arrives later | Popup stays hidden; reopening shows stored response | Automated app checks passed |
| Media-key F8 and releasing Command first | Matching chord/release handled; plain Play/Pause unaffected | Mocked event tests passed |
| Display scaling/layout changes | Preserve aspect ratio or return explicit layout error | Automated capture tests passed |
| Sleep/wake, revoked permissions, competing shortcuts, OS/browser updates | Requires a fresh physical acceptance check | Not verified |

Passing this matrix describes behavior only on the tested OS/browser versions.
Restricted assessment applications can still block shortcuts, screenshots, or
external applications independently of browser focus.
