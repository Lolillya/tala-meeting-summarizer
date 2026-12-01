# Tala frontend

Electron + React + Tailwind v4. Run `npm run dev`. Checks: `npm run lint`, `npm run typecheck`, `npm test`.

`npm test` runs `scripts/vitest.mjs`, which switches to the real path of the current folder first. That makes it work from a shell that starts in `c:\...` as well as `C:\...`; plain `npx vitest` from `c:\...` loads React twice and fails with "Invalid hook call".

## API client (Phase 5)

`src/api/` has the types and interfaces from `docs/api-contract.md` (`TalaApi`, `MeetingsApi`, `ProcessingApi`, `MeetingApi`, `SettingsApi`). Screens import only those interfaces.

- **Real client:** `src/api/http/`. `createHttpApis({ baseUrl, token })` builds all five from one connection. The base URL and session token come from `window.tala.backend()` (Electron starts the backend). Every call sends `Authorization: Bearer <token>`. An error body becomes `ApiError` (code, message, details); an unreachable backend becomes a plain `Error`. Requests send only the contract's fields.
- **One event stream:** `http/events.ts` reads `GET /events` with `fetch` (no `EventSource`, it can't send headers) and shares it between every client. It reconnects after 1 s, doubling up to 5 s, and treats 45 s of silence as a dead connection (the backend pings every 15 s). `http/resync.ts` then reads `GET /jobs` and `GET /recordings/current` and replays what changed as the events the screens already handle.
- **Audio:** `http/audio.ts` plays the two tracks with `<audio>` elements on `GET /meetings/{id}/audio/{track}?token=`, the only route that takes the token in the URL. `release()` lets go of the files before Delete; `dispose()` ends playback.
- **Not built yet (F3):** the export save dialog and PDF, Open folder and the folder picker. Their client methods reject with a plain error until Electron provides them.
- **Summaries:** the client calls `POST /meetings/{id}/summary` only when the user presses Generate summary, Regenerate summary or Try again.

## Scenarios build (fakes and `?scenario=`)

The in-memory fakes (`src/api/fake/`) and `?scenario=` exist only for the Playwright suite and for design checks. They load through `src/renderer/scenario-kit.ts`, behind `import.meta.env.VITE_TALA_SCENARIOS === '1'`, so a normal build drops them.

- `npm run build`: the normal build, with no fakes.
- `npm run build:e2e`: the same build with `VITE_TALA_SCENARIOS=1`. Run it before `npx playwright test` in `e2e/`, with `TALA_NO_BACKEND=1` (the suite sets it). The scenarios run on this build only when the backend is off.
- `npm run build:check`: runs the normal build, then fails if `out/` contains `scenario`, `first-run-welcome`, `Weekly product sync` or `createFake` (whole-line comments are ignored). Run it before packaging. Running `node scripts/check-no-scenarios.mjs` right after `build:e2e` fails, which shows the check works.

## Scenarios

Pick one with the dev panel (bottom right, dev only) or the URL: `?scenario=<name>&theme=light|dark|system`. Changing the scenario starts new fakes, so state resets.

### Record

| Scenario | Shows | Notes |
|---|---|---|
| `ready` | Record · Ready | |
| `recording` | Record · Recording | starts at 00:14:32 |
| `stopping` | Record · Stopping | stays on this step |
| `mic-silent` | Record · Mic silent | |
| `no-computer-audio` | No computer audio | tick consent to match the design |
| `no-microphone` | No microphone | tick consent |
| `disk-full` | Disk full | tick consent, press Start recording |
| `mic-blocked` | Microphone blocked | tick consent |
| `recording-960x600` | Recording at the minimum size | Electron resizes the window to 960 × 600 |
| `offline` | Backend not answering | not designed yet |

### Meetings

| Scenario | Shows | Notes |
|---|---|---|
| `meetings` | Meetings · List | the 8 meetings of the design |
| `meetings-many` | A long list | 60+ rows, every status, very long titles (scroll and truncation) |
| `meetings-empty` | Meetings · Empty | |
| `meetings-search` | A search with results | the box starts with "sync" |
| `meetings-no-results` | A search with no results | the box starts with "zebra"; not designed yet |
| `meetings-960x600` | The list at the minimum size | Electron resizes the window to 960 × 600 |
| `meetings-offline` | Backend not answering | not designed yet |

The Meetings item in the sidebar (or rail) opens the list from any scenario. Write summary and Retry change a row to Writing summary, then Done after 3 seconds.
