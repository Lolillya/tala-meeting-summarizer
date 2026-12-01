# Tala architecture

> **Owner:** `architect`. Last updated 2026-12-01, with API contract v1.2 (Phase 5 integration, `docs/plans/phase-5-integration.md`).
> **Binding inputs:** `.claude/CLAUDE.md` (principles and stack), `docs/api-contract.md` v1.2 (the only frontend–backend agreement), `design-system/claude.md` (what the designs decided).

Tala is one Windows desktop app for one person on one PC. There are no servers, accounts or cloud storage. The only thing that leaves the PC is transcript text sent to the Claude API, and only after the user presses Generate summary.

## 1. Components

```
┌──────────────────────── Electron (main process) ────────────────────────┐
│ makes the session token, spawns the backend (--port 0, reads TALA_PORT=),│
│ polls /health, "Tala is starting…" gate, /shutdown on quit; serves     │
│ app://tala; IPC: export + Save dialog, PDF (printToPDF), Open folder by  │
│ meeting id, folder picker, Open settings, notifications                  │
│   ┌──────────── Renderer: React + TypeScript + Vite ────────────┐        │
│   │ shadcn/ui screens from docs/designs/, tokens.css, theme      │        │
│   │ (frontend-only), first-run flag (frontend-only)              │        │
│   │ fetch + Bearer token ──► REST    one shared SSE reader ◄─ SSE│        │
│   └──────────────────────────────────────────────────────────────┘        │
└──────────────────────────────┬───────────────────────────────────────────┘
                               │ http://127.0.0.1:{port}/api/v1 only
┌──────────────────────────────▼──── Backend: Python 3.12–3.13, FastAPI ──┐
│ api/        routes, one error shape, token check, CORS (one origin)      │
│ events      SSE publisher (thread-safe; workers publish into it)         │
│ jobs        in-memory jobs, one worker thread per kind:                  │
│               transcribe · summary · model_download                      │
│ devices     WASAPI default mic + loopback, blocked-mic check (winreg),   │
│             sound check (levels only, 60 s timeout)                      │
│ recording   one session; TrackWriter per track (silence padding);        │
│             stop → convert to 16 kHz mono → queue transcribe             │
│ transcription  faster-whisper; per-track progress; echo removal; merge   │
│ summary     prompt + anthropic SDK (180 s timeout); error mapping        │
│ storage     SQLite (WAL) + FTS5; meeting folders                         │
│ export      md / docx (python-docx) / txt; Save to the meeting folder    │
│ recovery    start-up repair of interrupted meetings; nothing auto-runs   │
│ config      settings.json, data dir, api_key_set()                       │
└────────┬──────────────────────┬─────────────────────────┬────────────────┘
         │ PyAudioWPatch         │ files                   │ HTTPS (text only)
   mic + loopback        Documents\Meeting Notes\…     Claude API
                         %LOCALAPPDATA%\Tala\…
```

| Component | Owner | Notes |
|---|---|---|
| Electron main (`frontend/src/main/`) | `frontend-dev` (Phase 4–5) | Starts and stops the backend, serves `app://tala`, owns every file path and native dialog (§1.1). |
| React renderer | `frontend-dev` | Hand-written types in `frontend/src/api/*-types.ts` mirror contract §3; real HTTP clients in `frontend/src/api/http/`; in-memory fakes only in a `VITE_TALA_SCENARIOS=1` build. |
| e2e fake backend (`backend/tests/e2e_server.py`) | `backend-dev` | The real backend with faked audio, Whisper and Claude, for Playwright (§1.2). Never packaged. |
| FastAPI backend (`backend/tala/`) | `backend-dev` | Package `tala`, run as `python -m tala --port <n>`; tests in `backend/tests/`. |
| Contract | `architect` | `docs/api-contract.md`. |

### 1.1 Electron main process (Phase 5)

**Start.**
1. Take the single-instance lock. A second Tala focuses the first window and quits.
2. Register `app://tala` and serve the built renderer from it. Under `npm run dev` the window loads the Vite dev server instead.
3. Make a 32-byte session token. Spawn the backend with `TALA_SESSION_TOKEN` and `TALA_ALLOWED_ORIGIN` (`app://tala`, or the dev server's origin under `npm run dev`):
   - unpackaged: `backend/.venv/Scripts/python.exe -m tala --port 0`, cwd `backend/`;
   - packaged: `resources/backend/tala-backend.exe --port 0`.
4. Read `TALA_PORT=<n>` from stdout. Poll `GET /health` for up to 60 s. Until it answers, the window shows "Tala is starting…" with Retry.
5. The preload exposes `tala.backend()` (`{baseUrl, token}`), `onBackendState` and `retryBackend`. After a retry the clients take the new URL and token and refetch.

**Quit.**
1. If a recording runs, ask first ("Stop and quit" or "Keep recording").
2. `POST /shutdown`, then wait up to 30 s for the process to exit.
3. Then kill the whole process tree (`taskkill /PID <pid> /T /F`).
4. If Electron itself dies, the backend sees its stdin close and shuts down the same clean way.

**IPC.** Every handler first checks that the sender is the app's own page. The renderer never passes a file path.

| Channel | Input | What main does |
|---|---|---|
| `tala:backend`, `tala:backend-retry`, `tala:backend-state` | none | Backend URL, token and state; restart on Retry |
| `tala:export` | `{meetingId, format}` (`md`, `docx`, `txt`) | Fetches `GET /meetings/{id}/export`, keeps only the basename of the `Content-Disposition` name, shows the Save dialog, writes the bytes. Returns the file name or `null`. |
| `tala:export-pdf` | `{meetingId}` | A hidden window loads `app://tala/index.html?print=<id>` (the summary as on screen, forced light theme, no sidebar, tabs or buttons), then `printToPDF` (A4). The user's window and saved theme are untouched. Same Save dialog. |
| `tala:open-folder` | `{meetingId}` | Reads `folder_path` from `GET /meetings/{id}`. Opens it with `shell.openPath` only if it matches `^[A-Za-z]:[\\/]` and `fs.stat` says it's a directory. |
| `tala:pick-folder` | none | `showOpenDialog` (open or create a directory). Returns the path or `null`; the renderer sends it to `PATCH /settings`, and the backend validates it. |
| `tala:notify` | `{kind: 'transcript' \| 'summary', meetingId}` | Only when the window isn't focused. Main writes the text and reads the title from the backend. A click focuses the window. |
| `tala:open-settings-page` | one of `ms-settings:privacy-microphone`, `ms-settings:sound` | `shell.openExternal` on that fixed list only |
| `tala:set-theme`, `tala:quit` | theme name / none | Title-bar theme; quit through the quit order above |
| `tala:dev-resize` | width, height | Dev only (scenario switch); does nothing when packaged |

**Renderer to backend.** REST with `Authorization: Bearer <token>`. `?token=` only on the audio URL. **One** SSE connection for the whole app, read by a small `fetch` + `ReadableStream` parser: it ignores `:` comment lines and empty event names, reconnects with a 1–5 s backoff, and then refetches `GET /recordings/current`, `GET /jobs` and the meeting on screen. CSP allows `connect-src` and `media-src` on `http://127.0.0.1:*`.

**Scenario gate.** The fakes, the scenario switch and `?scenario=` load only through a dynamic import behind `import.meta.env.VITE_TALA_SCENARIOS === '1'`, so Vite drops them from a normal build. `npm run build:check` fails if the normal build contains scenario or fake-only strings. The dev switches (`TALA_NO_BACKEND`, `TALA_BACKEND_MODULE`, `VITE_TALA_SCENARIOS`, `tala:dev-resize`) do nothing when `app.isPackaged`.

### 1.2 End-to-end test backend

`python -m tests.e2e_server --port 0` (cwd `backend/`, picked by Electron through `TALA_BACKEND_MODULE=tests.e2e_server`) runs the real `tala` app with:
- `FakePyAudio` plus a pump thread that feeds non-silent chunks at real-time pace, and the blocked-mic check patched to "not blocked";
- a fake Whisper model whose segments fit a few seconds of audio;
- `FakeAnthropic` (summary starts with `## Overview`);
- a `socket.connect` guard that allows only `127.0.0.1`.

It exits 2 unless `TALA_DATA_DIR` is set and lies under the system temp folder. It seeds `settings.json` with a temp output folder, so a test never writes to `Documents\Meeting Notes` and never calls the real Claude. The placeholder Playwright suite keeps running with no backend (`TALA_NO_BACKEND=1` on a scenario build).

## 2. Data flow

```
 user ticks consent ─► POST /recordings
                          │
   mic ──────────────► mic.capture.wav       (native rate, silence-padded to wall clock)
   loopback ─────────► computer.capture.wav  (native rate, silence-padded to wall clock)
                          │   audio.levels ~10/s ─► Recording screen
 user presses Stop ─► stopping: close, convert to 16 kHz mono ─► mic.wav, computer.wav
                          │   (capture files deleted after a good conversion)
                          ▼
                    transcribe job (local, faster-whisper)
                      per track: skip if silent → segments + words + talk time
                      echo removal (drop mic lines that repeat computer audio)
                      merge in time order ─► transcript.txt + segments in SQLite + FTS
                          │
                          ▼
                    transcript_ready ── Tala waits. Nothing is sent anywhere.
                          │
 user presses Generate summary ─► POST /meetings/{id}/summary
                          │
                    summary job: transcript text + title, date, attendees, notes,
                                 your_name ─► Claude API ─► Markdown body
                          │
                    summary.md (header + disclaimer + body) + summary fields in SQLite
                          ▼
                        done ── Regenerate repeats the summary job only
```

Failures branch off without losing anything: `transcription_failed` keeps the audio (Try again, Use base model); `summary_failed` keeps the transcript and any previous summary (Try again).

## 3. Folder layout

### Repository

```
tala/
├── .claude/                 project guide, learnings, agents, skills
├── design-system/           pen.dev file, tokens.json, colour rules, design notes
├── docs/
│   ├── api-contract.md      the contract (v1.2)
│   ├── api-contract-review.md
│   ├── architecture.md      this file
│   ├── openapi.json         offline schema dump (python -m tala.openapi)
│   ├── plans/               phase plans (phase-3-backend.md, phase-5-integration.md)
│   ├── testing.md           manual Windows checklist (qa-tester)
│   └── designs/             PNG exports of the 25 screens
├── prototype/               meeting_recorder.py (reference only; reused, not run)
├── backend/
│   ├── pyproject.toml
│   ├── tala/
│   │   ├── __main__.py      python -m tala --port <n>
│   │   ├── config.py  storage.py  audio_files.py  devices.py  recording.py
│   │   ├── transcription.py  models.py  summary.py  export.py  recovery.py
│   │   ├── events.py  jobs.py  pipeline_transcribe.py  pipeline_summary.py
│   │   └── api/             app.py, errors.py, security.py, routes_*.py
│   └── tests/               pytest; fakes/ for PyAudio, Whisper, Anthropic; e2e_server.py
├── frontend/
│   └── src/
│       ├── main/            Electron main: backend spawn and quit, app://tala, IPC handlers
│       ├── preload/         the tala.* bridge (no paths in, only backend URL and token out)
│       ├── shared/          types shared by main and renderer
│       ├── api/             *-types.ts, http/ (real clients, one SSE reader), fake/ (scenario build only)
│       ├── renderer/        React screens
│       └── styles/tokens.css  generated, never edited by hand
└── e2e/                     Playwright: placeholder suite (no backend) and flow-real-backend.spec.ts
```

### On the user's PC

```
%LOCALAPPDATA%\Tala\                 (TALA_DATA_DIR overrides it, used by tests)
├── settings.json                    written atomically (temp file, then replace)
├── tala.db                          SQLite, WAL mode, schema version in PRAGMA user_version
├── models\                          Whisper models (small ≈ 0.5 GB)
└── logs\tala.log                    no API key, no token, no query strings, no transcript text

%USERPROFILE%\Documents\Meeting Notes\        (Settings › Storage › Folder)
└── 2026-11-24 1000 Weekly product sync\      "<YYYY-MM-DD HHMM> <safe title>", " (2)" if taken
    ├── mic.capture.wav  computer.capture.wav  only while recording or stopping
    ├── mic.wav          computer.wav          16 kHz mono 16-bit (~80 MB per track for 42 min)
    ├── transcript.txt                         "[hh:mm:ss] Me: …" lines
    ├── summary.md                             header + disclaimer + body
    └── summary.docx     summary.txt           only after Save to the meeting folder
```

## 4. Key decisions (and why)

| # | Decision | Why |
|---|---|---|
| 1 | **Summary only on request.** Stopping queues `transcribe` only; Claude runs only from `POST /meetings/{id}/summary`. | The designs' flow and the privacy principle: nothing leaves the PC without a click. Also lets the user read the transcript first. |
| 2 | **Two jobs, one worker per kind** (in-memory, threads). SQLite status is the lasting record. | A summary (about 1 min) never waits behind a long transcription (20 min or more on a CPU). No queue server needed for one user. |
| 3 | **SSE, not WebSocket**, read with a fetch-based client. | One-way events are all we need; SSE is plain HTTP, works with the Bearer header and needs no extra dependency. |
| 4 | **Session token + one allowed origin**, `127.0.0.1` only, `?token=` only for audio. | Other programs and web pages can reach localhost; the token stops them. `<audio>` can't send headers. |
| 5 | **Speakers are `me` and `others`**, never display names. `your_name` goes only into the prompt. | The prototype keyed speakers by label, which broke on rename. The screens always show Me and Others. |
| 6 | **Capture at native rate, convert to 16 kHz mono at stop.** | WASAPI gives 48 kHz stereo (~480 MB per track for 42 min). Whisper needs 16 kHz mono anyway; it cuts files to ~80 MB. |
| 7 | **Blocked mic = registry ConsentStore `Deny`** (user, desktop apps, machine) or an access error on open; exact silence for 2 s is a `MIC_SILENT` warning. | Windows doesn't report the block through PortAudio; a policy can still deliver silence. |
| 8 | **Sound check never writes and stops itself after 60 s** unless the Record screen renews it. | A closed screen or a crashed renderer must not keep the mic open. |
| 9 | **Refuse to start below 2 GB free; stop cleanly when the disk fills.** | About 1.4 GB per hour for two native-rate tracks before conversion. Keep what was recorded. |
| 10 | **Crash recovery repairs, never resumes.** Start-up rebuilds WAV headers, converts, and marks meetings failed with a plain reason. | Auto-running work after a crash would surprise the user (and must never call Claude). |
| 11 | **Meeting folder isn't renamed on edit.** | Windows locks open files (playing audio, Explorer); renaming could fail halfway. The title lives in SQLite. |
| 12 | **Delete renames the folder first, then removes rows, then the files.** A lock makes the rename fail, so nothing is removed (`FILE_IN_USE`). | No half-deleted meetings. |
| 13 | **Search with SQLite FTS5**, no paging. | Built into Python's `sqlite3`; one user's history is small enough to list in full. |
| 14 | **Whisper models in `%LOCALAPPDATA%\Tala\models`**, downloaded by an explicit job. | The packaged app must find them; first run shows progress instead of a silent stall. |
| 15 | **Claude timeout 180 s, SDK errors mapped to plain codes.** | Long transcripts take time; the user needs an actionable reason (offline, bad key, busy). |
| 16 | **Summary always English, fixed sections starting `## Overview`.** No summary-language setting. | User decision 2026-11-28; the summary screen and Word export rely on fixed sections. |
| 17 | **Export md, docx, txt in the backend; PDF in Electron.** Save to the meeting folder writes `summary.docx` + `summary.txt`. | `python-docx` is free and offline; Chromium's `printToPDF` renders the summary as the user sees it with no PDF library. User decision 2026-11-28. |
| 18 | **No import of existing recordings in v1.** | User decision 2026-11-28. |
| 19 | **Theme and first-run flag are frontend-only.** | They never affect the backend; one less thing to keep in sync. |
| 20 | **Reuse the prototype** (`TrackWriter`, `Recorder`, `transcribe_track`, `remove_echo`, `merge_segments`, the summary prompt and its no-invented-facts rules). | It already works on real calls. The plan names the exact functions and line numbers. |
| 21 | **`POST /shutdown` and stdin-close both stop cleanly.** | Quitting mid-recording must leave closed, converted files, not a broken WAV. |
| 22 | **Renderer loads from `app://tala`, not `file://`; the allowed origin is the dev server's under `npm run dev`.** | A `file://` page sends `Origin: null`, which the backend refuses on purpose. The dev server has its own origin, so it must be the allowed one there, or every request fails CORS. |
| 23 | **Backend port 0; the backend prints `TALA_PORT=`.** | Electron can't pick a port that's sure to stay free; the backend binding it removes the race. |
| 24 | **Quit kills the whole process tree after the 30 s wait.** | A venv `Scripts\python.exe` is a launcher with the real Python as a child; killing only the launcher leaves an orphaned backend holding the mic and files. |
| 25 | **One SSE stream for the whole app, read by a small built-in parser.** | Chromium allows 6 connections per host; a stream per screen plus audio range requests would stall normal requests. Tala controls both ends of a fixed format, so no package is needed. |
| 26 | **The renderer never sends a file path over IPC.** Export, PDF and Open folder take a meeting id; main reads the path or file name from the backend. | A compromised renderer can't make main open or write an arbitrary path. |
| 27 | **Open folder checks only "drive-letter path to an existing directory"**, not "under the current output folder". | Meetings keep their folder after the output folder changes, so that check would break Open folder for older meetings. A directory can't be run. User decision 2026-12-01. |
| 28 | **Output folder must be a drive-letter path, checked before any filesystem call; a stored non-drive value falls back to the default.** | Touching `\\host\share` makes Windows sign in to that host, which can leak the user's NTLM hash. |
| 29 | **PDF = the summary as on screen, always light theme, no app chrome**, made by `printToPDF`. | User decision 2026-12-01. A shared document should look the same whatever theme the user runs, with no buttons in it. |
| 30 | **Fakes and scenarios exist only in a `VITE_TALA_SCENARIOS=1` build**, enforced by `build:check`. | The installed app must talk only to the real backend, and fake meeting data must never ship. |
| 31 | **Types hand-written, not generated** (contract §7.2). | The Phase 4 types already mirror the contract with tests; generating would rewrite every import for no user gain. `tala-contract-check` and the six-field settings copy catch drift. |
| 32 | **e2e runs the real backend with faked hardware and Claude, temp folders only, and a localhost-only socket guard.** | Proves the real HTTP and SSE path without a mic, a GPU, a key or network, and can't touch the user's Documents or call Claude by mistake. |

## 5. Risks

| Risk | Mitigation |
|---|---|
| Microphone blocked by Windows, or a policy that delivers silence | Registry check + open error (`MICROPHONE_BLOCKED`), `MIC_SILENT` warning; manual check on a real PC |
| No loopback device (no speakers, some USB headsets) | Record the mic only with `NO_COMPUTER_AUDIO`; Try again re-reads devices |
| Default device switched mid-call | TrackWriter pads silence so tracks stay in sync; manual check in `docs/testing.md` |
| Long CPU transcription | Separate workers, per-track progress, user can keep working; retry skips finished tracks |
| Whisper out of memory | `WHISPER_OUT_OF_MEMORY` with track and percent; Use base model (one-off) |
| Missing or invalid API key | `api_key_set` in status and settings; `API_KEY_MISSING` before any job; `API_KEY_INVALID` from Claude |
| Offline at Generate time or first model download | `NO_INTERNET`; transcript and audio kept |
| Large files | 16 kHz mono conversion; audio served with `Range` |
| Crash mid-recording | WAV header repair + `RECORDING_INTERRUPTED` |
| Recording while another meeting transcribes (CPU contention, dropouts) | Accepted for v1; manual listening check; revisit only if dropouts are heard |
| Orphaned `python.exe` after quit or an Electron crash | Process-tree kill after the 30 s wait; stdin close; manual Task Manager check |
| First launch over 60 s (cold disk, antivirus scanning the bundle) | "Tala is starting…" gate with Retry; manual check after a reboot |
| CSP blocks SSE or audio (port known only at run time) | `connect-src` / `media-src http://127.0.0.1:*`; the e2e test would fail |
| UNC output folder leaks an NTLM hash | Drive-letter check before any filesystem call (backend); same check in Open folder (main) |
| Fakes ship in the installer | Build-time gate plus `build:check` |
| Token exposed to a compromised renderer | Accepted: the renderer needs it. Limited by CSP, Markdown rendered with raw HTML off, and no path over IPC |
| Privacy and consent | Consent enforced by the API; key never logged or returned; audio never uploaded; Claude called from one route only; the user's company may need IT approval before work use |
