# Tala API contract

> **Status:** v1.2 (2026-12-01): v1.1 plus the Phase 5 integration decisions (see the change log). No endpoint or field was removed or renamed. Build against this version. It applies all 10 changes in `docs/api-contract-review.md` and the user's answers to its open questions.
> **Owner:** `architect`. Only the architect edits this file. Others propose changes (see "Changing this contract").

This is the single agreement between the **frontend** (Electron + React) and the **backend** (local FastAPI service). If the code and this file disagree, this file is right until it's changed through the process at the bottom. How the parts fit together is in `docs/architecture.md`.

---

## 1. Basics

| Item       | Rule                                                                                                                        |
| ---------- | --------------------------------------------------------------------------------------------------------------------------- |
| Base URL   | `http://127.0.0.1:{port}/api/v1`. Electron starts the backend with `--port 0`; the backend binds a free port on 127.0.0.1 and prints `TALA_PORT=<n>` as its only stdout line. Exit code 2 means bad settings, 3 means it couldn't start (one plain line on stderr). See `docs/packaging-notes.md`. |
| Network    | The backend binds to `127.0.0.1` only. It never listens on `0.0.0.0` or a LAN address. There is no `--host` option.        |
| Format     | JSON, UTF-8, with `snake_case` field names                                                                                  |
| Times      | ISO 8601 in UTC, e.g. `"2026-11-28T06:00:00Z"`. The frontend shows local time.                                              |
| Durations  | Whole seconds, e.g. `"duration_s": 2530`. Transcript positions are seconds with one decimal, e.g. `"start_s": 41.2`.        |
| Sizes      | Bytes, e.g. `"size_bytes": 84512345`. The frontend formats them ("80.6 MB").                                                |
| IDs        | Opaque strings: `mtg_` or `job_` plus 32 hex characters (UUID v4), e.g. `"mtg_4f1c2a9b0d3e4c7f8a1b2c3d4e5f6a7b…"`.                                    |
| Tracks     | Always the keys `"me"` (the microphone, file `mic.wav`) and `"others"` (computer audio, file `computer.wav`).               |
| Versioning | The `/api/v1` prefix. Breaking changes need `/api/v2` and a new contract version.                                           |

### Authentication (local session token)

Other programs on the PC, or a web page open in a browser, could try to call `127.0.0.1`. To prevent this:

1. At launch, Electron generates a random 32-byte token and passes it to the backend in the environment variable `TALA_SESSION_TOKEN`. The backend refuses to start without it. Electron also sets `TALA_ALLOWED_ORIGIN` to the page's origin: `app://tala` in the built app (the renderer loads from that protocol, never `file://`, whose `"null"` origin is refused), or the dev server's origin (for example `http://localhost:5173`) under `npm run dev`. The packaged app always uses `app://tala`.
2. Every request must send `Authorization: Bearer <token>`. Requests without it, or with a wrong one, get `401 UNAUTHORIZED`.
3. **One exception:** `GET /meetings/{id}/audio/{track}` also accepts `?token=<token>`, because an `<audio>` element can't send headers. No other route accepts `?token=`.
4. `GET /health` is the only route that works without the token, so Electron can check that the backend has started.
5. CORS allows exactly `TALA_ALLOWED_ORIGIN`. Never `*`, and never the `"null"` origin.
6. Uvicorn's access log is off. Tala's own request log never includes query strings, so the token can't end up in a log.

### Privacy rules the API must keep

- **The API key never appears in a response, event, log or file.** It's read from the `ANTHROPIC_API_KEY` environment variable, and the API only reports `api_key_set: true/false`.
- **Audio is never sent anywhere.** Audio files are served only to the local frontend.
- **Only transcript text goes to Claude**, together with the meeting's title, date, attendees and notes, and only after the user presses Generate summary or Regenerate summary (`POST /meetings/{id}/summary`). No other route calls Claude. Tala always sends it to `https://api.anthropic.com` and ignores `ANTHROPIC_BASE_URL` (user decision, 2026-11-29).
- **Consent is required.** `POST /recordings` fails unless `consent_confirmed` is `true`.
- **The sound check writes nothing.** It publishes levels only and stops on its own (§4 Sound check).

---

## 2. Errors

Every failed request uses the same shape, with a matching HTTP status. This includes FastAPI's own validation errors and unexpected exceptions. In `docs/openapi.json` this shape is the `ErrorResponse` schema. Three refusals come from the server layer, before Tala's code, and answer with plain text instead: a wrong `Host` header (TrustedHost, 400), a CORS preflight from another origin (400), and a bad `Range` header on the audio route (400 or 416). The app never triggers them when used as intended.

```json
{
  "error": {
    "code": "MICROPHONE_BLOCKED",
    "message": "Windows is blocking your microphone. Turn on microphone access for desktop apps, then try again.",
    "details": {}
  }
}
```

- `code` is stable, in UPPER_SNAKE_CASE. The frontend decides what to do based on `code`.
- `message` is plain language, safe to show the user as-is, and follows the `tala-ui-copy` rules.
- `details` is extra data (may be `{}`), never secrets or tracebacks.

### Request errors (returned by a request)

| Code                        | HTTP | When                                                                                                                                   |
| --------------------------- | ---- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `UNAUTHORIZED`              | 401  | Missing or wrong session token                                                                                                         |
| `VALIDATION_ERROR`          | 422  | A request field is missing, invalid, unknown or read-only. `details.fields` is `{ "<field>": "<plain reason>" }`.                     |
| `NOT_FOUND`                 | 404  | The meeting, job, model or file doesn't exist                                                                                          |
| `CONSENT_REQUIRED`          | 400  | A recording was started without `consent_confirmed: true`                                                                              |
| `ALREADY_RECORDING`         | 409  | A recording is already running                                                                                                         |
| `NOT_RECORDING`             | 409  | Stop was called with no recording running                                                                                              |
| `MICROPHONE_BLOCKED`        | 409  | Windows privacy settings block microphone access. The recording can't start. (Record · Microphone blocked)                            |
| `NO_AUDIO_DEVICE`           | 409  | Neither a microphone nor computer audio is available. The recording can't start.                                                      |
| `DISK_FULL`                 | 507  | Less than 2 GB free on the output folder's drive, or the settings file couldn't be saved (`PATCH /settings`). `details.free_bytes`, `details.required_bytes`.                                      |
| `OUTPUT_FOLDER_UNAVAILABLE` | 409  | The output folder is missing or can't be written to (for example a removed USB drive). `details.path`.                                 |
| `MEETING_BUSY`              | 409  | The meeting is recording, stopping, transcribing or writing its summary, or has a queued job. Wait for it to finish.                  |
| `INVALID_STATE`             | 409  | The meeting isn't in a state that allows this (for example a summary before the transcript exists). `details.status`.                  |
| `API_KEY_MISSING`           | 409  | A summary was requested but `ANTHROPIC_API_KEY` isn't set. No job is created.                                                          |
| `FILE_IN_USE`               | 409  | Windows has a meeting file, or Tala's settings file, open in another program, so Tala can't delete or save it. Nothing changed. Show the message as is; on Settings, don't reuse the delete-dialog wording. |
| `BAD_REQUEST`               | 400, 413, 415 | The HTTP layer refused the request (malformed body, too large, wrong content type). A frontend bug; never shown to users as is. |
| `METHOD_NOT_ALLOWED`        | 405  | The path exists but not with this HTTP method (a frontend bug, never shown to users as is).                                            |
| `INTERNAL_ERROR`            | 500  | Anything unexpected. The details are logged, never sent to the frontend. `details.request_id` matches the backend log line.          |

### Job errors (stored on the meeting, sent in `job.failed`)

Jobs run in the background, so these never come back as an HTTP status. They appear in `Job.error`, in the `job.failed` event and in `Meeting.error` (§3 `MeetingError`, which adds `at`).

| Code                        | Job kind                       | Meeting status after         | `details`                              | When                                                                                         |
| --------------------------- | ------------------------------ | ---------------------------- | -------------------------------------- | -------------------------------------------------------------------------------------------- |
| `WHISPER_OUT_OF_MEMORY`     | `transcribe`                   | `transcription_failed`       | `{ "track", "percent", "whisper_model" }` | Whisper ran out of memory. The UI offers Try again and Use base model.                     |
| `TRANSCRIPTION_ERROR`       | `transcribe`                   | `transcription_failed`       | `{ "track", "percent" }`               | Any other Whisper failure                                                                    |
| `SILENT_RECORDING`          | `transcribe`                   | `transcription_failed`       | `{}`                                   | Both tracks are silent                                                                       |
| `NO_SPEECH`                 | `transcribe`                   | `transcription_failed`       | `{}`                                   | There is sound but Whisper found no speech                                                   |
| `DISK_FULL`                 | `transcribe`                   | `transcription_failed`       | `{ "free_bytes" }`                     | The disk filled while saving or converting the audio. The capture files are kept.            |
| `DISK_FULL`                 | `summary`                      | `summary_failed`             | `{ "free_bytes" }`                     | The disk filled while saving `summary.md`. The previous summary, if any, is kept. |
| `RECORDING_INTERRUPTED`     | (start-up recovery)            | `transcription_failed`       | `{ "recorded_s" }`                     | Tala or Windows closed during a recording. The audio up to that point is kept (repaired at start-up, converted by Transcribe now). `recorded_s: 0` means no audio was saved. |
| `TRANSCRIPTION_INTERRUPTED` | `transcribe`, start-up recovery | `transcription_failed`       | `{ "track", "percent" }`               | Tala closed while transcribing                                                               |
| `MODEL_DOWNLOAD_FAILED`     | `model_download`, `transcribe` | unchanged / `transcription_failed` | `{ "whisper_model" }`, plus `free_bytes` and `required_bytes` when the disk is full | The Whisper model couldn't be downloaded. Partial files are removed.                         |
| `NO_INTERNET`               | `model_download`, `transcribe`, `summary` | unchanged / `transcription_failed` / `summary_failed` | `{}` | No connection to the model download or to Claude                          |
| `CLAUDE_TIMEOUT`            | `summary`                      | `summary_failed`             | `{ "timeout_s": 180 }`                 | Claude didn't answer within the timeout (180 s). `message` says "within 3 minutes" (full word, as in the design). |
| `API_KEY_INVALID`           | `summary`                      | `summary_failed`             | `{}`                                   | Claude rejected the API key                                                                  |
| `CLAUDE_API_ERROR`          | `summary`                      | `summary_failed`             | `{}`                                   | Any other Claude API failure (rate limit, overloaded, server error). `message` explains.     |
| `SUMMARY_INTERRUPTED`       | (start-up recovery)            | `summary_failed`             | `{}`                                   | Tala closed while writing the summary                                                        |
| `INTERNAL_ERROR`            | any                            | the kind's failed status     | `{}`                                   | Anything unexpected; logged                                                                  |

`track` is `"me"` or `"others"`; `percent` is where that track stopped (0–100). A failed job **never deletes** audio, a transcript or a previous summary.

### Warning codes

Warnings aren't errors: the request succeeds, and they appear in a `warnings` list or a `recording.warning` event. Each is `{ "code": "...", "message": "..." }`.

| Code                | When                                                                                       |
| ------------------- | ------------------------------------------------------------------------------------------ |
| `NO_COMPUTER_AUDIO` | No loopback device, so only the mic is recorded. Others won't appear in the transcript.   |
| `NO_MICROPHONE`     | No microphone was found (not blocked, just absent), so only computer audio is recorded.   |
| `MIC_SILENT`        | The mic delivered exact silence for the first 2 s of a recording (a driver or policy may be blocking it). |

---

## 3. Shared objects

### `MeetingStatus`

| Status                 | Meaning                                                                                     | Next                                   |
| ---------------------- | ------------------------------------------------------------------------------------------- | -------------------------------------- |
| `recording`            | Tala is recording                                                                           | `stopping`, `transcription_failed` (start-up recovery) |
| `stopping`             | Recording ended; Tala is closing and converting the audio files (seconds)                   | `transcribing`, `transcription_failed` |
| `transcribing`         | A `transcribe` job is queued or running                                                     | `transcript_ready`, `transcription_failed` |
| `transcription_failed` | Transcription stopped. The audio is kept. `error` says why and where.                       | `transcribing` (Try again)             |
| `transcript_ready`     | The transcript is saved. **Tala waits for the user** to press Generate summary.             | `writing_summary`                      |
| `writing_summary`      | A `summary` job is running. While it waits in the queue, the meeting keeps its status and `GET /jobs` shows the job as `queued` | `done`, `summary_failed`               |
| `summary_failed`       | Claude didn't write the summary. The transcript, and any previous summary, are kept.        | `writing_summary` (Try again)          |
| `done`                 | The summary is saved                                                                        | `writing_summary` (Regenerate)         |

"Needs API key" is **not** a meeting status: it is `transcript_ready` (or `summary_failed`) plus `api_key_set: false` from `GET /status`.

### `MeetingError`

```json
{
  "code": "CLAUDE_TIMEOUT",
  "message": "Claude didn't answer within 3 minutes. Your audio and transcript are saved, so nothing from the meeting is lost.",
  "at": "2026-11-26T16:41:00Z",
  "details": { "timeout_s": 180 }
}
```

### `TrackInfo`

```json
{
  "track": "others",
  "file": "computer.wav",
  "device_name": "Speakers (Realtek)",
  "size_bytes": 84512345,
  "state": "failed",
  "percent": 41,
  "words": null,
  "talk_s": null
}
```

- `state`: `"pending"`, `"running"`, `"done"`, `"failed"` or `"silent"` (the track had no sound and was skipped).
- `percent`: transcription progress of this track, 0–100. For `failed`, it's where it stopped ("Stopped at 41%").
- `words`: word count once `done` ("Your mic transcribed · 1,812 words"), otherwise `null`. It counts what Whisper heard on that track **before** echo removal, so the Processing and Meeting screens show the same number. (`talk_s` is measured after echo removal.)
- `talk_s`: seconds of speech on this track (sum of segment lengths after echo removal), once `done`. The "Who talked" split is `talk_s` of each track over their sum.
- `size_bytes`: size of the 16 kHz mono WAV, or `null` while recording or stopping.

### `MeetingListItem` (used in lists)

```json
{
  "id": "mtg_4f1c2a9b0d3e4c7f8a1b2c3d4e5f6a7b",
  "title": "Weekly product sync",
  "started_at": "2026-11-24T10:00:00Z",
  "duration_s": 2530,
  "attendee_count": 6,
  "status": "done",
  "has_summary": true
}
```

`attendee_count` counts the names in `attendees`, split on commas and new lines.

### `Meeting` (full detail)

```json
{
  "id": "mtg_4f1c2a9b0d3e4c7f8a1b2c3d4e5f6a7b",
  "title": "Weekly product sync",
  "started_at": "2026-11-24T10:00:00Z",
  "ended_at": "2026-11-24T10:42:10Z",
  "duration_s": 2530,
  "attendees": "Maria Santos, Ken Ito, Priya Nair, Tomás Ruiz, Aisha Bello, Leo Park",
  "attendee_count": 6,
  "notes": "Release scope for 2.4\nConsent wording\nExport and the import bug",
  "consent_confirmed_at": "2026-11-24T10:00:00Z",
  "status": "done",
  "error": null,
  "active_job_id": null,
  "folder_path": "C:\\Users\\maria\\Documents\\Meeting Notes\\2026-11-24 1000 Weekly product sync",
  "tracks": [
    { "track": "me", "file": "mic.wav", "device_name": "Microphone Array (Realtek)", "size_bytes": 84512345, "state": "done", "percent": 100, "words": 1812, "talk_s": 1113 },
    { "track": "others", "file": "computer.wav", "device_name": "Speakers (Realtek)", "size_bytes": 84512345, "state": "done", "percent": 100, "words": 2406, "talk_s": 1417 }
  ],
  "files": [
    { "name": "mic.wav", "size_bytes": 84512345 },
    { "name": "computer.wav", "size_bytes": 84512345 },
    { "name": "transcript.txt", "size_bytes": 41984 },
    { "name": "summary.md", "size_bytes": 6144 }
  ],
  "transcript_whisper_model": "small",
  "has_summary": true,
  "summary_markdown": "## Overview\nThe team agreed to ship offline recording…",
  "summary_model": "claude-sonnet-5-5",
  "summary_model_label": "Claude Sonnet 5.5",
  "summary_written_at": "2026-11-24T10:44:00Z",
  "actions_missing_owner_or_due": 2
}
```

- `tracks` has one entry per recorded track, `me` first. A meeting recorded without computer audio has only `me`.
- `files` lists the files that exist in `folder_path` right now, with sizes (the side panel's Files section). A file that's missing is simply absent; the UI shows "—".
- `error` is `null` or a `MeetingError`. It's set in `transcription_failed` and `summary_failed`, and cleared when the next job for that meeting starts.
- `active_job_id` is the queued or running job for this meeting, or `null`.
- **"Made with"** fields: `transcript_whisper_model` (the Whisper model that made the transcript, `null` before), `summary_model`, `summary_model_label` (the display name, "Claude Sonnet 5.5"; never show the raw ID) and `summary_written_at`.
- `summary_markdown` is the summary **body**: it starts with `## Overview` and has no title or disclaimer header. `summary.md` on disk and the Markdown export have the header too.
- `actions_missing_owner_or_due`: the number of action-item rows whose owner is "Unassigned" or whose due date is "Not stated" (a row counts once). Drives the "Tala left them blank" note; `0` hides it. `null` when there's no summary.
- **A failed Regenerate keeps the previous summary.** In `summary_failed`, `has_summary` may be `true`: the old summary fields stay as they were, and the UI shows the failure above it.
- The summary sections are fixed: `## Overview`, `## Key decisions`, `## Action items` (table: Action | Owner | Due), `## Open questions and risks`, `## Discussion notes`. The summary is always written in English.

### `TranscriptSegment`

```json
{ "start_s": 41.2, "end_s": 44.8, "speaker": "me", "text": "Ana, can you own the Q4 report?" }
```

- `speaker` is `"me"` or `"others"`. The UI always shows them as **Me** and **Others**, coloured with `color/speaker/*`. `your_name` is used only inside the summary prompt.

### `Job`

```json
{
  "id": "job_91ab3c5d7e9f4a1b9c2d4e6f8a0b1c3d",
  "kind": "transcribe",
  "meeting_id": "mtg_4f1c2a9b0d3e4c7f8a1b2c3d4e5f6a7b",
  "state": "running",
  "stage": "transcribing",
  "percent": 80,
  "tracks": [
    { "track": "me", "state": "done", "percent": 100, "words": 1812 },
    { "track": "others", "state": "running", "percent": 60, "words": null }
  ],
  "whisper_model": "small",
  "message": null,
  "error": null,
  "created_at": "2026-11-28T07:01:00Z",
  "started_at": "2026-11-28T07:01:02Z",
  "finished_at": null
}
```

- `kind`: `"transcribe"`, `"summary"` or `"model_download"`. Stopping a recording queues **only** `transcribe`. Claude runs only in `summary`.
- `meeting_id`: `null` for `model_download`.
- `state`: `"queued"`, `"running"`, `"done"` or `"failed"`.
- `stage`: `null` while `state` is `"queued"` (the UI shows "Waiting"); otherwise:
  - `transcribe`: `"downloading_model"`, `"loading_model"`, `"transcribing"`, `"merging"`;
  - `summary`: `"writing_summary"` (no percent from Claude: `percent` stays `null` and the UI shows an indeterminate bar);
  - `model_download`: `"downloading_model"`.
- `percent`: 0–100 for the **whole job**, or `null` when unknown.
- `tracks`: per-track progress for `transcribe` jobs (fields as in `TrackInfo`), `null` for other kinds and while queued.
- `whisper_model`: the model for `transcribe` and `model_download` jobs, otherwise `null`.
- `message`: optional backend text, usually `null`; the frontend builds the progress line ("Transcribing computer audio… 60%") from `stage`, `tracks` and `percent` with `tala-ui-copy`.
- `error`: `null` or `{ "code", "message", "details" }` from the job-error table.
- One worker per kind: a `summary` job never waits behind a long transcription, and two `transcribe` jobs run one after the other.

### `Settings`

```json
{
  "your_name": "Maria Santos",
  "whisper_model": "small",
  "language": null,
  "claude_model": "claude-sonnet-5-5",
  "output_folder": "C:\\Users\\maria\\Documents\\Meeting Notes",
  "api_key_set": true
}
```

- `your_name`: 1–60 characters after trimming; default `"Me"`. Used only in the summary prompt (the transcript keeps Me and Others).
- `whisper_model`: one of the `whisper_models` names in `GET /settings/options`. Default `"small"`.
- `language`: `null` (detect automatically) or a language code from `GET /settings/options`.
- `claude_model`: one of the `claude_models` ids in `GET /settings/options`. Default `"claude-sonnet-5-5"`.
- `output_folder`: an absolute **drive-letter** path (it must match `^[A-Za-z]:[\\/]`, for example `C:\…` or `D:/…`) to a folder that exists and can be written to. UNC (`\\host\share`, `//host/share`), device (`\\?\`, `\\.\`) and drive-relative (`C:folder`) paths give `VALIDATION_ERROR` on `details.fields.output_folder` ("Tala needs a full folder path, like C:\Users\you\Documents."). The backend checks the form **before** any filesystem call, because touching a UNC path makes Windows sign in to that host. A stored value that isn't a drive-letter path (from an older version) is replaced by the default when settings load. Default `%USERPROFILE%\Documents\Meeting Notes`. Tala creates the default folder when it is saved through `PATCH /settings` or when the first recording starts; any other folder must already exist. `language` also accepts `""`, treated as `null`. A change affects **new** meetings only; existing meetings keep their `folder_path`.
- `api_key_set`: **read-only**, `true` when `ANTHROPIC_API_KEY` is set. Sending it in `PATCH` is a `VALIDATION_ERROR`.
- Not here, on purpose: the theme (frontend-only), the first-run "done" flag (frontend-only), a summary language (always English), and the prototype's echo removal, device and keep-audio options (always on, always auto, always keep).

---

## 4. Endpoints

### Health, status and shutdown

| Method | Path        | Auth | Response                                                                                                                                                                |
| ------ | ----------- | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| GET    | `/health`   | none | `200 { "status": "ok", "version": "0.1.0", "api_version": "1.0" }`                                                                                                      |
| GET    | `/status`   | yes  | `200 { "api_key_set": true, "whisper_model": "small", "whisper_model_ready": false, "recording": false, "soundcheck": false }`                                         |
| POST   | `/shutdown` | yes  | `202 { "stopping_recording": true }`. The backend stops the sound check, stops any recording **cleanly** (files closed and converted, a `transcribe` job queued), then exits. |

- `whisper_model_ready` is for the selected `whisper_model`: `true` when its files are in Tala's model folder.
- **Shutdown:** Electron calls `POST /shutdown` on quit and waits up to 30 s for the process to exit before killing it. The backend also shuts down the same way when its stdin closes (Electron died). A `transcribe` job that didn't finish becomes `TRANSCRIPTION_INTERRUPTED` at the next start; nothing restarts on its own. The frontend should ask before quitting during a recording.

### Settings

| Method | Path                | Body                                       | Response                                 |
| ------ | ------------------- | ------------------------------------------ | ---------------------------------------- |
| GET    | `/settings`         | none                                       | `200 Settings`                           |
| PATCH  | `/settings`         | any subset of `Settings` except `api_key_set` | `200 Settings` (the full updated object) |
| GET    | `/settings/options` | none                                       | `200 SettingsOptions` (below)            |

```json
{
  "whisper_models": [
    { "name": "tiny", "size_mb": 75, "recommended": false, "ready": false },
    { "name": "base", "size_mb": 145, "recommended": false, "ready": true },
    { "name": "small", "size_mb": 484, "recommended": true, "ready": true },
    { "name": "medium", "size_mb": 1530, "recommended": false, "ready": false },
    { "name": "large-v3", "size_mb": 3090, "recommended": false, "ready": false },
    { "name": "large-v3-turbo", "size_mb": 1620, "recommended": false, "ready": false }
  ],
  "claude_models": [
    { "id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5" }
  ],
  "languages": [
    { "code": null, "label": "Detect automatically" },
    { "code": "en", "label": "English" },
    { "code": "tl", "label": "Tagalog" }
  ]
}
```

- The backend owns these lists (sizes are approximate). Adding a Claude model or a language to them is **not** a contract change.
- Validation failures return `VALIDATION_ERROR` with `details.fields`, e.g. `{ "output_folder": "Tala can't save to this folder. Pick another one." }`.
- Choosing a Whisper model that isn't downloaded is allowed. `whisper_model_ready` turns `false`, and the next transcription (or `POST /models/whisper/{name}/download`) downloads it.

### Whisper models

| Method | Path                                | Response                                                                                                   |
| ------ | ----------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| POST   | `/models/whisper/{name}/download`   | `202 { "job_id": "..." }`. If that model is already downloading, returns the same job. If it's ready, `200 { "job_id": null }`. |

Models live in `%LOCALAPPDATA%\Tala\models`. Progress comes as `job.progress` with `kind: "model_download"`. Failures: `MODEL_DOWNLOAD_FAILED` or `NO_INTERNET`, with partial files removed. Unknown `name` gives `NOT_FOUND`.

### Audio devices and sound check

| Method | Path          | Body | Response                                                                                                              |
| ------ | ------------- | ---- | --------------------------------------------------------------------------------------------------------------------- |
| GET    | `/devices`    | none | `200 Devices` (below). Checks the Windows default devices each time it's called (Try again calls it again).           |
| POST   | `/soundcheck` | none | `200 { "devices": Devices, "expires_at": "...", "timeout_s": 60 }`. Starts the sound check, or extends it if running. Refused with `409 ALREADY_RECORDING` during a recording, and with `409 MICROPHONE_BLOCKED` or `409 NO_AUDIO_DEVICE` (with `details.devices`) when no device opens. |
| DELETE | `/soundcheck` | none | `204`. Stops it. Safe to call when it isn't running.                                                                  |

```json
{
  "microphone": { "state": "blocked", "name": null },
  "computer_audio": { "state": "ok", "name": "Speakers (Realtek)" }
}
```

- `state`: `"ok"`, `"not_found"` or `"blocked"` (`blocked` is only for the microphone). `name` is the device name, or `null` when unknown.
- **Blocked microphone** means the Windows privacy setting (`CapabilityAccessManager\ConsentStore\microphone`, `Value` = `Deny`) at the user, desktop-apps or machine level, or opening the mic fails with PortAudio's host error (`errno -9999`, how WASAPI access denied surfaces). Any other error opening the mic (bad sample rate, device unavailable) is `not_found`, so the recording still keeps computer audio. `GET /devices` re-reads the Windows defaults even while a sound check runs.
- **Sound check:** opens both devices and publishes `audio.levels` with `source: "soundcheck"`. It **writes no file and keeps no audio**. It stops on its own `timeout_s` (60 s) after the last `POST /soundcheck`; the frontend repeats `POST /soundcheck` about every 30 s while the Record screen is visible, and calls `DELETE` when it leaves. It also stops when a recording starts. Each stop sends `soundcheck.stopped`.

### Recording

Only one recording can run at a time.

| Method | Path                       | Body                                                                                                 | Response                                                                                                    |
| ------ | -------------------------- | ---------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| POST   | `/recordings`              | `{ "title": "Budget check-in", "attendees": "Maria Santos, Ken Ito", "notes": "", "consent_confirmed": true }` | `201 { "meeting_id": "mtg_…", "started_at": "...", "consent_confirmed_at": "...", "tracks": ["me", "others"], "warnings": [] }` |
| GET    | `/recordings/current`      | none                                                                                                 | `200 { "meeting_id": "...", "state": "recording", "started_at": "...", "elapsed_s": 872, "tracks": ["me","others"], "warnings": [] }`, or `200 null` when nothing is recording |
| POST   | `/recordings/current/stop` | none                                                                                                 | `202 { "meeting_id": "...", "duration_s": 1320 }`. The meeting moves to `stopping`, then `transcribing`.   |

- `title` is optional; an empty title becomes "Meeting". `attendees` and `notes` are optional.
- `consent_confirmed` other than `true` gives `400 CONSENT_REQUIRED`, and no device is opened. Other fields: `title` up to 200 characters, `attendees` up to 2,000, `notes` up to 20,000; unknown fields give `VALIDATION_ERROR`. `MICROPHONE_BLOCKED` and `NO_AUDIO_DEVICE` carry `details.devices` (a `Devices` object), as on `POST /soundcheck`.
- Start is refused with `ALREADY_RECORDING`, `MICROPHONE_BLOCKED`, `NO_AUDIO_DEVICE`, `DISK_FULL` (under 2 GB free) or `OUTPUT_FOLDER_UNAVAILABLE`.
- If only one source works, the recording starts and `warnings` has `NO_COMPUTER_AUDIO` or `NO_MICROPHONE`.
- `state` in `/recordings/current` is `"recording"` or `"stopping"`.
- **Notes typed during the meeting** are saved with `PATCH /meetings/{id}` (send it with a debounce of about 1 s). There is no separate notes route.
- **Stopping** closes and converts both tracks to 16 kHz mono (`mic.wav`, `computer.wav`), then queues a `transcribe` job. **It never calls Claude.**
- **Disk full during a recording:** the recording stops on its own with what was written kept (`recording.stopped` with `reason: "disk_full"`), then continues like a normal stop.

### Meetings

| Method | Path                              | Body or query                                   | Response                                                                                                                  |
| ------ | --------------------------------- | ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| GET    | `/meetings`                       | `?q=&status=`                                   | `200 { "items": [MeetingListItem] }`, newest first, all meetings (no paging).                                            |
| GET    | `/meetings/{id}`                  | none                                            | `200 Meeting`                                                                                                             |
| PATCH  | `/meetings/{id}`                  | `{ "title"?, "attendees"?, "notes"? }`          | `200 Meeting`                                                                                                             |
| DELETE | `/meetings/{id}`                  | none                                            | `204`. Removes the meeting, its rows and search entry, and Tala's own files; files Tala didn't create and their folder are kept (see **Delete** below). |
| GET    | `/meetings/{id}/transcript`       | none                                            | `200 { "segments": [TranscriptSegment], "whisper_model": "small" }`, in time order                                       |
| GET    | `/meetings/{id}/audio/{track}`    | `track` = `me` or `others`; `?token=` allowed   | `200` or `206` `audio/wav`, with `Range` support; `HEAD` returns the same headers with no body (the media player probes with it)                                                                         |
| POST   | `/meetings/{id}/transcribe`       | `{ "whisper_model"?: "base" }`                  | `202 { "job_id": "..." }`: Try again (or Use base model) after a failed transcription                                    |
| POST   | `/meetings/{id}/summary`          | `{}`                                            | `202 { "job_id": "..." }`: Generate, Try again or Regenerate summary                                                     |
| GET    | `/meetings/{id}/export`           | `?format=md`, `docx` or `txt`                   | `200` file download                                                                                                       |
| POST   | `/meetings/{id}/export/save`      | none                                            | `200 { "folder_path": "...", "files": [{ "name": "summary.docx", "size_bytes": 18432 }, { "name": "summary.txt", "size_bytes": 5120 }] }` |

**Search (`q`).** Searches the title, attendees, notes, summary and transcript (SQLite FTS5). The backend treats `q` as plain words: each word must match, the last one as a prefix, and FTS syntax characters in the input have no effect. `status` filters by one `MeetingStatus`.

**Edit details (`PATCH`).** Allowed in every status, including during the recording (live notes). An empty `title` becomes "Meeting". Limits: title 200 characters, attendees 2,000, notes 20,000. The search entry is updated. The **meeting folder is not renamed** (Windows locks files that are open, and the audio may be playing), and the summary isn't changed (the UI says "Use Regenerate summary to update it").

**Delete.** Removes the meeting, its rows and search entry, and Tala's own files (audio, transcript, summary files); if the folder also holds files Tala didn't create, those files and the folder are kept. Refused with `MEETING_BUSY` while the meeting is recording, stopping, transcribing or writing its summary. If Windows has a file open (`FILE_IN_USE`), nothing is removed. The frontend must stop playing that meeting's audio and confirm with the user first.

**Transcript.** `INVALID_STATE` until the transcript exists (status `transcript_ready`, `writing_summary`, `summary_failed` or `done`).

**Audio.** `NOT_FOUND` when the track wasn't recorded or the file is gone. Not available while `recording` or `stopping`.

**Transcribe (Try again).** Allowed in `transcription_failed`, and for a stale `stopping` or `transcribing` meeting that has no live recording and no active job (otherwise `MEETING_BUSY` or `INVALID_STATE`). It clears the meeting's `error`. Without `whisper_model`, it uses the current setting and skips a track already transcribed with that model and language, unless that track ended with 0 words (No speech › Try again must transcribe it again). `whisper_model` is a **one-off** for this meeting (Use base model): it does not change Settings, and every track is transcribed again with it. The model is downloaded first if needed.

**Summary.** Allowed in `transcript_ready`, `summary_failed` and `done` (Regenerate), and for a stale `writing_summary` meeting with no active job. Checked before a job is created, in this order: `NOT_FOUND`, `MEETING_BUSY`, `INVALID_STATE` (also when the transcript has no text), `API_KEY_MISSING`. Each request makes exactly one Claude call with the transcript text and the meeting's details. On success, `summary.md` is replaced; on failure, the previous summary and `summary.md` stay byte for byte.

**Export.**
- `md`: `summary.md` as it is (header, disclaimer and body). Needs a summary, otherwise `INVALID_STATE`.
- `docx`: a Word document built from the summary sections (headings, bullets, the action-item table). Needs a summary. `docx` and `txt` use the meeting's **current** title, date and attendees; `md` keeps the header written with the summary.
- Save to the meeting folder (`POST /meetings/{id}/export/save`) writes both files or neither; `DISK_FULL` there carries `details.free_bytes`.
- `txt`: the summary as plain text (no `#`, `|` or `**`) followed by the transcript; without a summary, just the transcript. Needs a transcript.
- **PDF is made by Electron** (`webContents.printToPDF` of the rendered summary). There is no `pdf` format. The PDF is the summary as shown on screen, always in the **light theme**, with no app chrome (no sidebar, tabs or buttons). User decision, 2026-12-01.
- The download has `Content-Disposition: attachment; filename="2026-11-24 1000 Weekly product sync.md"` (Windows-safe). The frontend fetches it with the token and lets Electron show the Save dialog.
- **Save to the meeting folder** (`POST …/export/save`) writes `summary.docx` and `summary.txt` next to `summary.md`, replacing older copies. Needs a summary.

### Jobs

| Method | Path         | Response                                                     |
| ------ | ------------ | ------------------------------------------------------------ |
| GET    | `/jobs/{id}` | `200 Job`. Finished jobs are kept in memory until the backend restarts. |
| GET    | `/jobs`      | `200 { "items": [Job] }`: the queued and running jobs        |

Jobs are not saved. The meeting's status in SQLite is the lasting record.

---

## 5. Live events (Server-Sent Events)

`GET /events`, with the same `Authorization` header. The response has `Content-Type: text/event-stream`.

The browser's `EventSource` can't send headers, so the frontend reads the stream with its own small `fetch` + `ReadableStream` reader (no extra package). The app opens **one** stream and shares it between screens. It reconnects on its own. Events aren't replayed: after reconnecting, the frontend reads `GET /recordings/current`, `GET /jobs` and the meeting it shows, so it catches anything it missed.

The stream starts with an SSE comment line (`: connected`); clients ignore any message with an empty event name. Each event has a type and a JSON `data` body:

| Event                | When                                                  | `data`                                                                                                                  |
| -------------------- | ----------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `audio.levels`       | about 10 times a second while recording or sound-checking | `{ "source": "recording", "me": 0.42, "others": 0.10 }`: peak level 0–1 since the last event; `null` for a track that isn't open. `source` is `"recording"` or `"soundcheck"`. |
| `soundcheck.stopped` | the sound check stops                                 | `{ "reason": "timeout" }`: `"timeout"`, `"request"`, `"recording_started"` or `"error"`                                  |
| `recording.started`  | a recording starts                                    | `{ "meeting_id": "...", "started_at": "...", "tracks": ["me"], "warnings": [{ "code": "NO_COMPUTER_AUDIO", "message": "..." }] }` |
| `recording.warning`  | a problem appears during a recording                  | `{ "meeting_id": "...", "warning": { "code": "MIC_SILENT", "message": "..." } }`                                         |
| `recording.stopping` | the recording ends and files are being saved           | `{ "meeting_id": "...", "reason": "user" }`: `"user"`, `"disk_full"`, `"shutdown"` or `"error"` (any other write failure, or the 4 GiB WAV limit; the alert says the recording stopped and the audio up to that point is saved)                                     |
| `recording.stopped`  | the files are saved and converted                     | `{ "meeting_id": "...", "duration_s": 1320, "reason": "user", "job_id": "job_…" }`; `job_id` is the `transcribe` job, or `null` if saving failed |
| `job.progress`       | at least every 10%, at each stage change, and per track | a `Job`                                                                                                               |
| `job.done`           | a job finishes                                        | `{ "job_id": "...", "kind": "summary", "meeting_id": "...", "status": "done" }`; `status` is the meeting's new `MeetingStatus` (`null` for `model_download`) |
| `job.failed`         | a job fails                                           | `{ "job_id": "...", "kind": "transcribe", "meeting_id": "...", "error": { "code": "...", "message": "...", "details": {} } }` |
| `meeting.updated`    | a meeting is created, edited or changes status         | `{ "meeting_id": "...", "status": "transcript_ready" }`. Refetch what you show.                                         |
| `meeting.deleted`    | a meeting is deleted                                  | `{ "meeting_id": "..." }`                                                                                               |
| `ping`               | after 15 s with no other event                        | `{}`                                                                                                                    |

- The live "Who's talking" lanes on the Recording screen are drawn from `audio.levels` (a track counts as talking above a level the frontend picks).
- Desktop notifications ("Tala shows a notification when the summary is ready") are Electron's job, on `job.done`.

---

## 6. Screen states

Every state in `design-system/claude.md` and `docs/designs/`, and what drives it.

| Screen                              | Driven by                                                                                                                                       |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Record · Ready                      | `GET /devices` both `ok`; `POST /soundcheck` + `audio.levels` (`source: "soundcheck"`); consent checkbox gates `POST /recordings`              |
| Record · Recording (and 960 × 600)  | status `recording`; `recording.started`, `audio.levels` (`source: "recording"`), `GET /recordings/current` for the timer; `consent_confirmed_at`; notes via `PATCH /meetings/{id}` |
| Record · No computer audio          | `computer_audio.state: "not_found"`; start succeeds with warning `NO_COMPUTER_AUDIO`; Try again = `GET /devices`                                |
| Record · No microphone              | `microphone.state: "not_found"`; start succeeds with warning `NO_MICROPHONE`; Try again = `GET /devices` |
| Record · Microphone blocked         | `microphone.state: "blocked"`; start refused with `MICROPHONE_BLOCKED`; Open settings is Electron (`ms-settings:privacy-microphone`)          |
| Record · Mic silent                 | status `recording`; `recording.warning` with `MIC_SILENT`; Open sound settings is Electron (`ms-settings:sound`) |
| Record · Disk full                  | start refused with `DISK_FULL` (`details.free_bytes`, `details.required_bytes`); Open settings goes to Settings (output folder) |
| Record · Stopping                   | `recording.stopping`, status `stopping` (`/recordings/current` `state: "stopping"`); neutral "Saving audio" badge until `recording.stopped` |
| Processing · Transcribing           | status `transcribing`; `job.progress` (`kind: "transcribe"`, `tracks[]` with `state`, `percent`, `words`); side panel from `Meeting.tracks[].device_name`, `duration_s`, `folder_path` |
| Processing · Transcribing (disk full) | `recording.stopped` with `reason: "disk_full"`, then status `transcribing` as usual; alert shown for this meeting |
| Processing · Writing summary        | status `writing_summary`; `job.progress` (`stage: "writing_summary"`, `percent: null`)                                                          |
| Processing · Transcription failed   | status `transcription_failed`; `error.code` `WHISPER_OUT_OF_MEMORY` with `details.track` and `details.percent`, `tracks[].state`; Try again / Use base model = `POST /meetings/{id}/transcribe` |
| Processing · Transcription failed (silent recording) | `error.code` `SILENT_RECORDING`; no Try again; Delete meeting = `DELETE /meetings/{id}` (after the confirm dialog) |
| Processing · Transcription failed (no speech) | `error.code` `NO_SPEECH`; Open settings (language), Try again = `POST /meetings/{id}/transcribe` |
| Processing · Transcription failed (recording interrupted) | `error.code` `RECORDING_INTERRUPTED` (`details.recorded_s`); Transcribe now = `POST /meetings/{id}/transcribe`. When `recorded_s` is `0` nothing was saved: show Delete meeting instead of Transcribe now |
| Processing · Transcription failed (transcription interrupted) | `error.code` `TRANSCRIPTION_INTERRUPTED` (`details.track`, `details.percent`); Try again = `POST /meetings/{id}/transcribe` |
| Meeting · Transcript ready          | status `transcript_ready`; `tracks[].words`, `duration_s`, `attendees`, `Settings.claude_model` label; Generate summary = `POST /meetings/{id}/summary` |
| Meeting · Summary (and 960 × 600)   | status `done`; `summary_markdown`, `summary_model_label`, `summary_written_at`, `actions_missing_owner_or_due`, `tracks[].talk_s` + transcript segments (Who talked), `files`, `transcript_whisper_model` (Made with) |
| Meeting · Transcript                | `GET /meetings/{id}/transcript`; Me/Others counts from `segments`                                                                               |
| Meeting · Audio                     | `GET /meetings/{id}/audio/{track}?token=`; `tracks[].file`, `device_name`, `size_bytes`; `folder_path` (shown only); Open folder = Electron IPC by meeting id (see More menu) |
| Meeting · Summary failed            | status `summary_failed`; `error.code` (`CLAUDE_TIMEOUT` with `details.timeout_s` and `error.at`, `NO_INTERNET`, `API_KEY_INVALID`, `CLAUDE_API_ERROR`, `SUMMARY_INTERRUPTED`); Try again = `POST /meetings/{id}/summary` |
| Meeting · Regenerate failed         | status `summary_failed` with `has_summary: true`; alert above the earlier summary, which stays; Try again = `POST /meetings/{id}/summary` |
| Meeting · Export menu               | `GET /meetings/{id}/export?format=` `md`, `docx` or `txt`, fetched by Electron main, which shows the Save dialog; PDF by Electron (light theme, summary only, no app chrome); Save to the meeting folder = `POST /meetings/{id}/export/save`                |
| Meeting · More menu                 | Open folder = Electron IPC **by meeting id**: main reads `folder_path` itself from `GET /meetings/{id}` and opens it only if it is a drive-letter path (`^[A-Za-z]:[\\/]`) to an existing directory. The renderer never passes a path. Edit details = `PATCH`; Delete = `DELETE` |
| Meeting · Edit details              | `PATCH /meetings/{id}`                                                                                                                          |
| Meeting · Delete dialog             | `DELETE /meetings/{id}`; `MEETING_BUSY`, `FILE_IN_USE`                                                                                          |
| Meetings · List                     | `GET /meetings?q=`; badge from `status`; row action Write summary (`transcript_ready`) and Retry (`summary_failed`) = `POST /meetings/{id}/summary`; `meeting.updated` |
| Meetings · Empty                    | `GET /meetings` returns `items: []`                                                                                                             |
| Settings                            | `GET/PATCH /settings`, `GET /settings/options`; `api_key_set: true` shows Found                                                                |
| Settings · Needs API key            | `api_key_set: false` (and `API_KEY_MISSING` from Generate). "Budget check-in is waiting" = newest meeting from `GET /meetings?status=transcript_ready` |
| First run · Welcome                 | static                                                                                                                                          |
| First run · About you               | `PATCH /settings` (`your_name`, `output_folder`)                                                                                                |
| First run · Check setup             | `GET /devices`, `GET /status` (`whisper_model_ready`, `api_key_set`); download = `POST /models/whisper/{name}/download` + `job.progress`       |
| First run · Check setup (downloading) | `whisper_model_ready: false`; `job.progress` with `kind: "model_download"` and `percent`; Finish setup stays enabled |

---

## 7. Keeping both sides in sync

1. **Backend:** the FastAPI request and response models (Pydantic) mirror the objects in section 3 exactly. The running backend does **not** serve `/openapi.json` (no unauthenticated schema on a local port). The schema is dumped offline: `python -m tala.openapi > docs/openapi.json` (uses `create_app().openapi()`), and the dump is committed.
2. **Frontend types are hand-written** in `frontend/src/api/*-types.ts`. They mirror section 3 and are covered by tests. They are not generated: generating `schema.ts` now would rewrite every import with no gain for the user. Drift is caught by `tala-contract-check` against `docs/openapi.json`, and the settings client copies only the known `Settings` fields, so a stray field never reaches the screens.
3. **Frontend fakes:** in-memory fakes in `frontend/src/api/fake/` and the `?scenario=` switch, built only with `VITE_TALA_SCENARIOS=1`. A normal build contains no fake and no scenario code, and `npm run build:check` fails if one ships.
4. **Checks:** `qa-tester` adds a backend test that every route in section 4 exists with the right method and status codes. `code-reviewer` runs the `tala-contract-check` skill before each commit that touches `frontend/src/api/` or the backend routes.

---

## 8. Changing this contract

1. Whoever needs a change (`frontend-dev`, `backend-dev` or `qa-tester`) describes it to `architect`: what to change, why, and an example.
2. `architect` updates this file, increases the version, and adds a line to the change log below.
3. If the change **breaks** either side (a removed field, a renamed path, a changed type), the user approves it first.
4. `architect` tells **both** `frontend-dev` and `backend-dev` exactly what changed.
5. Nobody codes against a change until it's in this file.

## Change log

| Version     | Date       | Change                                                                                                                                                                                                                                                                                                  |
| ----------- | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0.1 (draft) | 2026-11-28 | First draft, for architect review                                                                                                                                                                                                                                                                       |
| 1.0         | 2026-11-28 | Applied the 10 changes in `docs/api-contract-review.md` and the user's answers: transcribe and summary split (summary only on request), "minutes" renamed to "summary" everywhere, per-track progress and talk time, `me`/`others` speakers, device states and sound check, imports and paging cut, full error codes, Settings trimmed (no summary language), export md/docx/txt + Save to folder (PDF by Electron). Added `POST /shutdown`, no folder rename on edit, `actions_missing_owner_or_due`, sound-check timeout, "made with" fields, screen-state map. |
| 1.1         | 2026-11-29 | Clarifications from Phase 3 build reviews, no endpoint removed: `BAD_REQUEST` and `METHOD_NOT_ALLOWED` codes; `INTERNAL_ERROR` `details.request_id`; schema dumped offline (`docs/openapi.json`); queued jobs have null `stage`/`tracks`; ping after 15 s quiet and the `: connected` comment; stop reason `"error"`; POST /recordings limits and `details.devices`; POST /soundcheck 409s; blocked mic = registry Deny or errno -9999; Try again allowed for stale rows and clears `error`; `TrackInfo.words` is raw; summary `DISK_FULL`; POST /summary check order; timeout text "within 3 min"; delete keeps files Tala didn't create (user decision).; base URL: backend picks the port and prints `TALA_PORT=<n>`, exit codes 2 and 3; `HEAD` on the audio route; R1: `ErrorResponse` schema and the three plain-text server refusals, `writing_summary` starts when the job runs, disk-full details on `MODEL_DOWNLOAD_FAILED`, Claude base URL fixed |
| 1.2         | 2026-12-01 | Phase 5 integration, nothing removed or renamed: `TALA_ALLOWED_ORIGIN` is `app://tala`, or the dev server's origin under `npm run dev`; `output_folder` must be a drive-letter path (UNC and device paths give `VALIDATION_ERROR`, checked before any filesystem call; a stored non-drive value falls back to the default); `CLAUDE_TIMEOUT` text "within 3 minutes" (user decision); Open folder is Electron IPC by meeting id, main reads `folder_path` and opens only an existing drive-letter directory (user decision); PDF = the summary as on screen, light theme, no app chrome (user decision); one shared SSE stream with a built-in reader; §7.2 types hand-written, not generated; §7.3 in-memory fakes behind `VITE_TALA_SCENARIOS=1`, no MSW |
