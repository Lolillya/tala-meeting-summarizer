# Testing Tala

## Automated suites

| Suite | Where | Run |
|---|---|---|
| Frontend logic and components (Vitest + RTL, placeholder API) | `frontend/src/**/*.test.ts(x)` | `cd frontend && npm test` |
| Lint and types | `frontend/` | `npm run lint`, `npm run typecheck` |
| End to end in the real Electron window (Playwright `_electron`, placeholder API) | `e2e/tests/` | `cd frontend && npm run build`, then `cd e2e && npx playwright test` |
| Backend (pytest) | `backend/tests/` | see `.claude/skills/tala-test-mocks` |

Notes:
- **Drive-letter case.** A shell opened in `c:\...` (lower-case drive) used to make Vitest load React twice (57 tests failed with "Invalid hook call"). `npm test` now runs `frontend/scripts/vitest.mjs`, which switches to the real path first. Checked on 2026-11-29 with an explicit `cwd`: `npm test` gives the same 13 files and 139 tests from `c:\` and `C:\`, and `npm test -- <file>` passes arguments through. Calling `npx vitest` directly from `c:\` still breaks component tests, so use `npm test`.
- The e2e suite also runs the IPC checks with Electron started from a lower-case `c:\...` path (`hardening.spec.ts`), because the main process compares page paths and a case mismatch once refused every IPC call without any error.
- The e2e suite starts one Electron window per test, so a full run takes 15 to 20 minutes on a busy PC. Run one file while working: `npx playwright test meetings`.
- `@playwright/test` is pinned to 1.55.1 in `e2e/package.json`. Run `npm audit` in `e2e/` after changing it.
- Window size: the window uses `useContentSize`, so 960 x 600 is the content area. Windows rounds it up by 1 px at 125% scaling (961 x 601).
- The e2e suite launches `frontend/node_modules/electron/dist/electron.exe`. If it is missing, run `node install.js` inside `frontend/node_modules/electron`.
- Set `TALA_SHOTS` to a folder to choose where screenshots go (default `e2e/shots`).
- Tests use the in-memory fake in `frontend/src/api/fake/` or `frontend/src/renderer/test/stub-api.ts`. No audio hardware, Whisper, Claude or network.
- Known open bugs are written as `it.fails` / `test.fail`. Remove the marker when the bug is fixed.

## Manual checklist (real Windows PC only)

Run before each release, on Windows 10 and 11 if possible. Tick consent every time.

**Real call audio**
- [ ] Join a Teams call, play a colleague's voice. "Computer audio" meter moves in the sound check and while recording.
- [ ] Same with Zoom and Meet in a browser.
- [ ] Speak into the mic. "Your mic" meter moves. After the meeting, Me and Others lines are in the right lanes.

**Headphones vs. speakers**
- [ ] Headset: computer audio is captured, no echo of the colleague on the Me track.
- [ ] Laptop speakers: the colleague's voice leaks into the mic; the transcript still reads sensibly.
- [ ] Unplug the headset mid-recording: Tala keeps recording and shows no crash.
- [ ] No speakers or headset at all: "Tala can't hear your computer audio" appears, Try again works after plugging in.

**Microphone privacy setting**
- [ ] Settings > Privacy > Microphone: turn off access for desktop apps. Tala shows "Windows is blocking your microphone"; Start recording stays off.
- [ ] "Open settings" opens that Windows page. Turn access back on, press Try again, Start recording works.
- [ ] Mute the mic switch on a headset: "Your mic is silent" appears within a few seconds; "Open sound settings" opens Sound.

**GPU vs. CPU (Phase 5+)**
- [ ] A PC without an NVIDIA GPU transcribes on CPU and finishes, with progress moving.
- [ ] A PC with CUDA uses the GPU and is clearly faster.

**Window and display**
- [ ] Resize to the 960 x 600 minimum: no sideways scroll, Start/Stop recording always in view.
- [ ] Below 1100 px wide the sidebar is the 56 px icon rail.
- [ ] 125% and 150% Windows display scaling look right.
- [ ] Theme: Light, Dark, Match Windows. Change Windows between light and dark while Tala is open; Match Windows follows. The title bar matches.

**Consent and privacy**
- [ ] Start recording cannot be pressed without the consent box, with the mouse or the keyboard.
- [ ] Task Manager / Resource Monitor: no network traffic from Tala while recording and transcribing.
- [ ] Nothing is sent to Claude until Generate summary is pressed.

**Screen reader and keyboard**
- [ ] Narrator reads "Recording", "Saving audio" and the alerts when they appear.
- [ ] The whole Record screen can be used with the keyboard alone.
