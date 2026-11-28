# Tala architecture

> **Owner:** `architect`. Last updated 2026-11-28, with API contract v1.0.
> **Binding inputs:** `.claude/CLAUDE.md` (principles and stack), `docs/api-contract.md` v1.0 (the only frontend–backend agreement), `design-system/claude.md` (what the designs decided).

Tala is one Windows desktop app for one person on one PC. There are no servers, accounts or cloud storage. The only thing that leaves the PC is transcript text sent to the Claude API, and only after the user presses Generate summary.

## 1. Components

```
┌──────────────────────── Electron (main process) ────────────────────────┐
│ picks a free port, makes the session token, spawns the backend,          │
│ polls /health, calls /shutdown on quit; Open folder, Open settings,      │
│ Save dialog, PDF (printToPDF), desktop notifications                     │
│   ┌──────────── Renderer: React + TypeScript + Vite ────────────┐        │
│   │ shadcn/ui screens from docs/designs/, tokens.css, theme      │        │
│   │ (frontend-only), first-run flag (frontend-only)              │        │
│   │ fetch + Bearer token ──► REST     fetch-event-source ◄── SSE │        │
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
| Electron main | `frontend-dev` (Phase 4–5) | Starts and stops the backend. Opens folders only from a `folder_path` the backend returned. |
| React renderer | `frontend-dev` | Types generated from `docs/openapi.json` (offline dump); MSW mocks until the backend exists. |
| FastAPI backend (`backend/tala/`) | `backend-dev` | Package `tala`, run as `python -m tala --port <n>`; tests in `backend/tests/`. |
| Contract | `architect` | `docs/api-contract.md`. |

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
│   ├── api-contract.md      the contract (v1.0)
│   ├── api-contract-review.md
│   ├── architecture.md      this file
│   ├── plans/               phase plans (phase-3-backend.md)
│   ├── testing.md           manual Windows checklist (Phase 3, qa-tester)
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
│   └── tests/               pytest; fakes/ for PyAudio, Whisper, Anthropic
└── frontend/                Phase 4: Electron + React (src/styles/tokens.css is generated)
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
| Privacy and consent | Consent enforced by the API; key never logged or returned; audio never uploaded; Claude called from one route only; the user's company may need IT approval before work use |
