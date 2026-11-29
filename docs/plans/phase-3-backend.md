# Phase 3 plan: backend

> **Goal:** a local FastAPI service on `127.0.0.1` that records, transcribes, writes summaries on request and keeps the meeting history, exactly as `docs/api-contract.md` v1.0 says.
> **Author:** `architect`, 2026-11-28. **Inputs:** `.claude/CLAUDE.md`, `docs/api-contract.md` (DRAFT v0.1), `docs/api-contract-review.md` (accepted direction), `prototype/meeting_recorder.py`, `docs/designs/`.

## Where we stopped (2026-11-29): all tasks and gates done, waiting for the user's review

- **Done (build → QA → review → fixes, each committed):** B1–B18.
- **Q1:** done 2026-11-29 (1910 default + 11 `slow` tests; two shuffled runs, seeds 1129 and 77, via a throwaway seeded shuffle plugin because pytest-randomly isn't installed).
- **R1:** done 2026-11-29 (privacy checklist all pass; Contract OK after fixes; 1923 default + 11 `slow` tests). User decision: Claude base URL fixed to `https://api.anthropic.com`, `ANTHROPIC_BASE_URL` ignored.
- **D1:** done 2026-11-29 (`README.md` and `CHANGELOG.md` at the repo root; the README's run steps were checked against a real `python -m tala --port 0`).
- **Next:** the user reviews Phase 3 and runs the "Backend (Phase 3): manual Windows checks" in `docs/testing.md` (Definition of done item 4). Then Phase 5 wires Electron to the backend.
- **Checks:** from `backend\`: `.venv\Scripts\python.exe -m pytest` (~5 min; deselects `slow`), `.venv\Scripts\python.exe -m pytest -m slow` (~2.5 min, real subprocess), `.venv\Scripts\ruff.exe check .`, `.venv\Scripts\ruff.exe format --check .`, `.venv\Scripts\pyright.exe --pythonpath .venv\Scripts\python.exe`.
- **Git:** commit only `backend/` and the docs the backend work touches; another session works in `frontend/`, `e2e/` and `docs/testing.md` and pushes `main`. No `Co-Authored-By` trailer (CLAUDE.md). Branch `backup/pre-reword` holds the pre-reword history and can be deleted once confirmed.
- **Manual checks still owed on real hardware:** listed in the QA and review notes per task; Q1 collects them into `docs/testing.md`.

## Definition of done for Phase 3

1. Every endpoint and event in `docs/api-contract.md` **v1.0** exists in `backend/`. `tala-contract-check` reports "Contract OK" for the backend side.
2. `pytest`, `ruff check` and `pyright` pass on a PC with **no microphone, no speakers, no Whisper model and no network**.
3. Tests prove the Tala rules: consent is required, Claude is never called before Generate summary, only transcript text goes to Claude, the API key never appears in a response, log or file, and a failed step keeps the audio and transcript.
4. The user has run the manual checklist in `docs/testing.md` once on their own PC: a real call is recorded, transcribed to "transcript ready", and summarized after pressing Generate.
5. The README explains backend setup, and the CHANGELOG has a Phase 3 entry. The user has reviewed the phase.

## Dependency diagram

```
 may start now                     blocked on the user's answers
 ─────────────                     ─────────────────────────────
 B1 skeleton                       T0 contract v1.0 (architect)
  ├─ B2 config + settings file          │
  ├─ B3 SQLite + folders + FTS5         │
  ├─ B4 track writer + 16 kHz convert   │
  ├─ B5 transcription logic             │
  └─ B6 summary prompt + Claude call    │
                                        ▼
 B7 API foundation (T0, B1, B2) ── B8 settings + status API
  └─ B9 events + jobs ─┬─ B10 devices + blocked mic + sound check
                       ├─ B11 recording session (B3, B4, B10)
                       ├─ B12 Whisper model download (B5)
                       ├─ B13 transcription job (B3, B5, B12)
                       └─ B14 summary job (B6, B13)
 B15 meetings API (B3, B7) ── B16 export (B14, B15)
 B17 crash recovery (B11, B13, B14)
 B18 packaging readiness (B7, B11)
                                        ▼
 Q1 qa-tester ──▶ R1 code-reviewer ──▶ D1 docs-writer ──▶ user review
```

## Ground rules for every task

- **Owner of all B tasks:** `backend-dev`. Only `backend-dev` edits `backend/`.
- **Package:** `backend/tala/` (CLAUDE.md: the internal package name is `tala`). Tests in `backend/tests/`. The `tala-test-mocks` fixtures patch the libraries themselves (`pyaudiowpatch.PyAudio`, `faster_whisper.WhisperModel`, `anthropic.Anthropic`), so modules must look them up at call time (`import faster_whisper`, or a function-local import), never `from faster_whisper import WhisperModel` at module top. Checks run from `backend\`: `.venv\Scripts\python.exe -m pytest`, `.venv\Scripts\ruff.exe check .`, `.venv\Scripts\pyright.exe --pythonpath .venv\Scripts\python.exe`.
- **Tests:** every task adds pytest tests that use the `tala-test-mocks` fakes (`FakePyAudio`, `FakeWhisperModel`, `FakeAnthropic`). No mic, no model download, no network, no `sleep`, nothing written outside `tmp_path`.
- **Reuse, don't rewrite.** Copy the named prototype functions, then change only what the task says. Keep their comments that explain why.
- **Naming:** "summary" in every name. The word "minutes" must not appear in `backend/` (a test greps for it).
- **Tasks marked "may start now"** don't depend on Task 0. Everything else waits for contract v1.0. If v1.0 changes something an early task built, `backend-dev` adjusts it in the first later task that touches the module.
- **New dependency:** `python-docx` (MIT, free, offline) for Word export. `av` (PyAV) is already installed by faster-whisper; declare it explicitly because B4 uses it directly. Nothing else.

---

## Task 0: apply the reviewed changes and finalize `docs/api-contract.md` to v1.0

- **Status:** **done** 2026-11-28. Contract is v1.0; `docs/architecture.md` written. v1.0 has no `summary_language` (B2 drops it); B12's routes are `GET /settings/options` and `POST /models/whisper/{name}/download`.
- **Owner:** `architect`. **Depends on:** the user's answers to the open questions: answered 2026-11-28 (import cut, summary always English, "Save to the meeting folder" writes docx + txt, Python 3.12–3.13).
- **Files:** `docs/api-contract.md`, `docs/architecture.md` (new), `docs/api-contract-review.md` (status line).
- **Does:** applies the 10 changes in `docs/api-contract-review.md`, plus these details found while planning:
  - `POST /shutdown` (token required) so Electron can stop the backend cleanly, finishing any recording first;
  - the meeting folder is **not** renamed when the title is edited (Windows locks open files);
  - the count of action items left without owner or due date (the "Tala left them blank" note);
  - `soundcheck` stops on its own after a timeout, so a closed screen can't keep the mic open;
  - the `"made with"` fields (Whisper model, Claude model, summary time).
- **Done when:** the contract says v1.0 with a change-log line; it has no "minutes" outside the change log; every screen state in `design-system/claude.md` maps to a status, error code or event; `docs/architecture.md` has components, data flow, folder layout and key decisions; both `frontend-dev` and `backend-dev` are told exactly what changed.

---

## Can start now (no contract dependency)

### B1. Project skeleton
- **Status:** done 2026-11-28 (27 tests; QA and code review fixes applied).
- **Depends on:** none. **May start now.**
- **Files:** `backend/pyproject.toml`, `backend/tala/__init__.py`, `backend/tests/conftest.py`, `backend/tests/fakes/{audio,whisper,claude}.py`, `backend/.gitignore`.
- **Reuses:** `prototype/requirements.txt` for the dependency list.
- **Does:** `requires-python = ">=3.12,<3.14"` (works on this PC's 3.13 and on 3.12; tightened if the user decides otherwise). Runtime deps: fastapi, uvicorn, pydantic, faster-whisper, av, anthropic, PyAudioWPatch, python-docx. `[dev]` extra: pytest, pytest-asyncio, httpx, ruff, pyright. pytest config in `pyproject.toml`. An autouse fixture blocks `socket.connect` so any accidental network call fails the test. `.gitignore`: venvs, `*.wav`, `.env`, model folders.
- **Done when:** `pip install -e backend[dev]` works; `pytest` runs a smoke test plus a test that the three fakes import; `ruff check backend` and `pyright backend` are clean; a test that opens a socket fails with a clear message.
- **Risks addressed:** Python 3.13 vs CLAUDE.md (range covers both), accidental network or hardware use in tests.

### B2. Config, paths and the settings file
- **Status:** done 2026-11-28 (106 tests total; QA and code review fixes applied: settings lock + `update_settings`, bounded retry on Windows sharing errors, BOM, origin check, 32-char token).
- **Depends on:** B1. **May start now** (add or drop `summary_language` after T0).
- **Files:** `backend/tala/config.py`, `backend/tests/test_config.py`.
- **Reuses:** `DEFAULT_CONFIG` 42–66 (trimmed per review change 9), `load_config` 69–74, `output_root` 77–80.
- **Does:** reads `TALA_SESSION_TOKEN`, `TALA_ALLOWED_ORIGIN`, `TALA_DATA_DIR` (default `%LOCALAPPDATA%\Tala`). Settings live in `<data dir>\settings.json`, written atomically (temp file, then replace). Default output folder `~/Documents/Meeting Notes`. `api_key_set()` returns `bool(os.environ.get("ANTHROPIC_API_KEY"))` and nothing else.
- **Done when:** tests cover defaults on first run, a corrupt `settings.json` falls back to defaults without crashing, an interrupted write leaves the old file intact, an output folder that doesn't exist or can't be written is rejected, and `api_key_set()` follows `monkeypatch.setenv/delenv`. No test reads the real `%LOCALAPPDATA%`.
- **Risks addressed:** missing API key reported as a state, settings corruption.

### B3. SQLite storage, meeting folders and FTS5
- **Status:** done 2026-11-28 (268 tests total; QA and review fixes: folder-loop hang, secure delete, UUID ids, per-track raw segments with model and language, required consent record, migrations list, UTC `Z` timestamps).
- **Depends on:** B1, B2. **May start now.**
- **Files:** `backend/tala/storage.py`, `backend/tests/test_storage.py`.
- **Reuses:** `safe_name` 83–86, `new_meeting_folder` 89–98.
- **Does:** standard-library `sqlite3` at `<data dir>\tala.db`, WAL mode, schema version in `PRAGMA user_version`. Tables: meetings (with status, error JSON, talk time per track, model names, folder path), segments (meeting, track, start, end, text), and an FTS5 table over title, attendees, notes, summary and transcript. `safe_name` also handles Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`) and trailing spaces.
- **Done when:** tests cover illegal characters, reserved names, trailing dots and spaces, the 60-character cap, empty title becomes "Meeting", a duplicate folder gets " (2)"; FTS5 is available in this Python's `sqlite3` (a test asserts it); search finds a word in each of the five fields; deleting a meeting removes its rows and its search entry.
- **Risks addressed:** Windows path quirks, search without a server.

### B4. Track writer and 16 kHz mono conversion
- **Status:** done 2026-11-28 (333 tests total; review fixes: lazy decode (no full-file load), writer never raises in the callback (`error`, `disk_full`, `size_limit` flags), 4 GiB cap, shared `tala.fsutil.retry_on_permission_error`).
- **Depends on:** B1. **May start now.**
- **Files:** `backend/tala/audio_files.py`, `backend/tests/test_audio_files.py`.
- **Reuses:** `TrackWriter` 105–178 unchanged in behaviour (wall-clock placement, `GAP_TOLERANCE_S`, silence padding at close, peak level and `read_level`).
- **Does:** adds three things around it. (1) Disk full: an `OSError` with `ENOSPC` while writing marks the writer `disk_full`, stops accepting data and closes the file cleanly. (2) `convert_to_16k_mono(src, dst)` streams the native capture (for example 48 kHz stereo) through PyAV into a 16 kHz mono 16-bit WAV, then deletes the capture file. (3) `repair_wav_header(path)` rebuilds the RIFF and data sizes from the file size after a crash.
- **Done when:** tests use the prototype's `now=` argument (no clock, no sleep) for silence padding, gap tolerance and padding at close; level peaks reset after reading; a synthetic 48 kHz stereo WAV in `tmp_path` converts to 16 kHz mono with the same length within 20 ms; a WAV with zeroed header sizes opens correctly after repair; a fake writer that raises `ENOSPC` sets `disk_full` and keeps what was written.
- **Risks addressed:** file size (about 480 MB to about 80 MB per track for 42 minutes), WAV crash recovery, disk full.

### B5. Transcription logic
- **Status:** done 2026-11-28 (414 tests total; review fixes: CUDA warm-up with CPU fallback, short-reply echo rule, `local_files_only=True` default, `model_ready()` for B12, one cached model, silence threshold 0.002). Known limit: mic interjections of common words inside long others speech can still be dropped as echo (tune on real calls; raw segments are kept).
- **Depends on:** B1. **May start now.**
- **Files:** `backend/tala/transcription.py`, `backend/tests/test_transcription.py`.
- **Reuses:** `Segment` 351–356, `load_whisper` 362–392 (auto device, CUDA then CPU fallback, cache), `wav_has_sound` 395–409, `transcribe_track` 412–431, `remove_echo` 441–461, `merge_segments` 464–473, `fmt_time` 476–478, `format_transcript` 481–482.
- **Does:** speakers are the keys `"me"` and `"others"`, never display names. `transcribe_track` reports a callback `(track, percent, words)`. `format_transcript` writes the fixed labels Me and Others. Talk time per track is the sum of segment lengths after echo removal and before merging. Echo removal is always on.
- **Done when:** with `FakeWhisperModel`: mic segments become `me`, `computer.wav` segments become `others`, and the merge is in time order; echo lines are dropped; progress rises per track as the generator is consumed; `fail_after` raises and the partial result says which track and what percent; a silent track is skipped and makes no lines; renaming `your_name` doesn't change any speaker key; `WhisperModel` is never built unpatched.
- **Risks addressed:** Whisper out of memory (where it stopped), speaker mix-ups on rename.

### B6. Summary prompt and Claude call
- **Status:** done 2026-11-28 (479 tests total; review fixes: `MAX_TOKENS` 16000 and any `stop_reason` other than `end_turn` fails the summary, `## Overview` required, transcript tags escaped and marked as data, actionable 4xx message, timeout text "within 3 min", header Length in prose).
- **Depends on:** B1. **May start now** (recheck the error codes against v1.0).
- **Files:** `backend/tala/summary.py`, `backend/tests/test_summary.py`.
- **Reuses:** `SYSTEM_PROMPT` 489–513, `build_user_message` 516–528, `summarize` 531–551, `minutes_header` 554–568 (renamed `summary_header`).
- **Does:** the first heading is `## Overview`; the other sections follow the meeting-summary screen. The prompt says the transcript's "Me" is `your_name` and "Others" may be several people. The no-invented-facts rules stay word for word. The client is built with a timeout of at least 120 s (use 180 s). SDK errors map to codes: timeout to `CLAUDE_TIMEOUT`, authentication to `API_KEY_INVALID`, connection to `NO_INTERNET`, everything else to `CLAUDE_API_ERROR`. A helper counts action-item rows with "Unassigned" or "Not stated".
- **Done when:** with `FakeAnthropic`: the system prompt contains "Never invent names, dates, numbers or decisions" and starts its format with `## Overview`; the call's `messages` contain only text (no bytes); each SDK error maps to its code; no key in the env gives `API_KEY_MISSING` without building a client; the fake key never appears in `caplog.text` or the returned text; the header disclaimer says "summary".
- **Risks addressed:** honest output, missing or invalid key, Claude timeout, offline.

---

## After Task 0 (contract v1.0)

### B7. API foundation: app, errors, token, CORS, health
- **Status:** done 2026-11-28 (550 tests total). Review changed the design: pure-ASGI default-deny `AuthMiddleware` (only `GET /api/v1/health` is open; `?token=` only on `/meetings/{id}/audio/(me|others)`), pure-ASGI `CatchAllMiddleware` (type + request id only, never a traceback), `TrustedHost` 127.0.0.1/localhost, `BAD_REQUEST` code, schema dumped offline with `python -m tala.openapi`. New routers: `tala/api/routes_x.py` with `router = APIRouter()`, add to the `ROUTERS` tuple in `app.py`; no auth code in routes.
- **Depends on:** T0, B1, B2.
- **Files:** `backend/tala/api/app.py`, `backend/tala/api/errors.py`, `backend/tala/api/security.py`, `backend/tala/api/routes_health.py`, `backend/tests/test_api_foundation.py`.
- **Does:** `create_app()` with the `/api/v1` prefix; one error shape for every error, including FastAPI's own 422 and unexpected 500s (details logged, never sent). Bearer token check on every route except `/health`; `?token=` accepted **only** on the audio route. CORS allows exactly `TALA_ALLOWED_ORIGIN`, never `*` and never `"null"`. Uvicorn's access log is off; our own request log never includes query strings. Calls `config.session_token()` and `config.allowed_origin()` at startup so a missing or unsafe value fails fast (`allowed_origin` already rejects `*`, `null` and non-origin strings). Compare tokens with `secrets.compare_digest`.
- **Done when:** tests: no token or a wrong token gives 401 in the contract shape; `/health` works without a token; `?token=` is refused on any other route; a preflight from another origin, or from `null`, gets no CORS allow header; a forced exception returns `INTERNAL_ERROR` without the traceback; a request with `?token=secret` leaves no `secret` in `caplog.text`.
- **Risks addressed:** other programs or web pages calling `127.0.0.1`, token leaks in logs.

### B8. Settings and status endpoints
- **Status:** done 2026-11-28 (674 tests total; review fixes: first-run PATCH creates the default folder, lone surrogates and control characters rejected, whitespace-only key is not set, `model_ready` requires `model.bin`, fixed plain field messages, save errors mapped to `FILE_IN_USE` / `DISK_FULL`). Seams for later tasks: `tala.status.recording_active()` / `soundcheck_active()` (B10, B11), `tala.options.WHISPER_MODELS` (B12).
- **Depends on:** B7.
- **Files:** `backend/tala/api/routes_settings.py`, `backend/tests/test_api_settings.py`.
- **Does:** `GET` and `PATCH /settings` per v1.0, with `api_key_set` read-only; `GET /status` (the v1.0 fields: key set, model and model ready, recording, sound check; no active-job field). From B2 review: `GET` returns `output_folder` as `str(config.effective_output_folder(s))`, never the stored `""` (test: absolute path on first run). `PATCH` uses a separate pydantic model with `extra="forbid"` (unknown fields and `api_key_set` give `VALIDATION_ERROR`), applies `model_dump(exclude_unset=True)` through `config.update_settings` (holds the lock; never overwrites a file it couldn't read), and calls `validate_output_folder` (map `OutputFolderError` to `VALIDATION_ERROR` with `details.fields.output_folder`). One shared value validator (your_name 1–60 after trimming, the model and language lists from `/settings/options`) is used by both `PATCH` and `load_settings`; an invalid stored value falls back to its default. Don't cache settings; jobs copy the settings they need when queued. If `save_settings` still gets `PermissionError` after its retries (about 200 ms), return a plain error, not a 500.
- **Done when:** tests: `PATCH` with a bad model, an unwritable folder, or an unknown field returns `VALIDATION_ERROR` with `details.fields`; a valid `PATCH` persists across a new app instance; no response body contains the env key value; `api_key_set` follows the env.
- **Risks addressed:** missing API key shown as the needs-API-key state.

### B9. Event channel and job runner
- **Status:** done 2026-11-29 (764 tests total). API for later tasks: `app.state.hub.publish(name, dict)` (encoded once; bad names or payloads are dropped and logged, never raised); `app.state.jobs.submit(kind, work, *, meeting_id, whisper_model, on_failed, unless_busy)` → `Job` (raises `MeetingBusy`); `work(ctx)` returns the new `MeetingStatus` and calls `ctx.update(stage, percent:int, tracks, message)`; raise `JobError(code, message, details)` to fail; on `ctx.cancelled` raise the `*_INTERRUPTED` code; `runner.active_job_for(meeting_id)`; `close_streams_and_stop(runner, hub, timeout)` for B18.
- **Depends on:** B7.
- **Files:** `backend/tala/events.py`, `backend/tala/jobs.py`, `backend/tala/api/routes_events.py`, `backend/tala/api/routes_jobs.py`, `backend/tests/test_events_jobs.py`.
- **Does:** SSE at `/events` with a `StreamingResponse` (no new dependency), `ping` every 15 s. A thread-safe publish that worker threads can call. Jobs are in memory, with one worker thread per job kind (`transcribe`, `summary`, `model_download`), so a summary never waits behind a long transcription. The meeting status in SQLite is the lasting record.
- **Done when:** tests: a published event reaches a subscriber in order; a slow subscriber doesn't block publishers; the ping interval is injectable (no sleep in tests); two queued transcribe jobs run one after the other; a job that raises ends `failed` with a plain message and a `job.failed` event; `GET /jobs/{id}` and the running-jobs list match the contract.
- **Risks addressed:** long transcription never blocks the API.

### B10. Devices, blocked microphone and sound check
- **Status:** done 2026-11-29 (865 tests total). One module RLock `devices._audio_lock` guards every PortAudio lifecycle call (never taken in a callback or `tick()`). B11 API: `with devices.claim_for_recording():` (stops any sound check with `recording_started`, sets the flag; open and start the recording streams inside, under `_audio_lock`), `devices.release_recording()` after closing; second claim raises `RecordingActive` → `ALREADY_RECORDING`. Reuse `new_pyaudio`, `discover`, `open_input(start=False)`, `open_sources`, `close_streams`, `Meter`. Mic `blocked` only for registry Deny or errno -9999. Conftest guard blocks real PyAudio and the consent registry keys in all tests.
- **Depends on:** B9, B4.
- **Files:** `backend/tala/devices.py`, `backend/tala/api/routes_devices.py`, `backend/tests/test_devices.py`.
- **Reuses:** `Recorder.find_devices` 193–210, `_try_open` 229–247, the device listing logic in `list_devices` 326–344.
- **Does:** each source is `ok`, `not_found` or `blocked`. Blocked mic: read with `winreg` the `Value` under `...\CapabilityAccessManager\ConsentStore\microphone` (HKCU, its `NonPackaged` subkey, and HKLM); `Deny` at any of them means blocked. The sound check opens both devices, publishes levels only (no file, no buffer kept) and stops after the v1.0 timeout or on request.
- **Done when:** tests with `FakePyAudio`: no loopback gives `not_found` for computer audio; a mocked registry `Deny` at each of the three places gives `blocked`; `open` raising `OSError` errno -9999 for the mic gives `blocked` (other errnos give `not_found`); the sound check emits level events from `push()` and writes no file in `tmp_path`; it stops on its own when the injected clock passes the timeout; streams are closed after stop.
- **Risks addressed:** blocked-mic detection, no loopback device, privacy of the sound check.

### B11. Recording session
- **Status:** done 2026-11-29 (1068 tests total). `app.state.recorder` (start/stop/current/shutdown). Callback only queues; one writer thread per track; level thread runs safety checks (`MIC_SILENT`, disk full, write error, 4 GiB) and stops with reason `disk_full` or `error`. Stop returns 202 at once; the stop thread converts, then `submit(transcribe, unless_busy=True)`. B13 fills `tala/pipeline_transcribe.py` (`make_transcribe_work`, `on_transcribe_failed` writes SQLite only; the recorder publishes `meeting.updated`; `finish_captures(folder)`). Shutdown: `tala.api.app.shutdown_all(recorder, runner, hub, 20, 5)`. Event order on stop: `recording.stopping` before `meeting.updated(stopping)`.
- **Depends on:** B3, B4, B10.
- **Files:** `backend/tala/recording.py`, `backend/tala/api/routes_recording.py`, `backend/tests/test_recording.py`.
- **Reuses:** `Recorder` 181–323 (start, `_open`, stop), the consent check from `start_recording` 752–756.
- **Does:** start refuses without `consent_confirmed: true`, when already recording, when no source is usable, and when free space is under the v1.0 threshold (`DISK_FULL`). It creates the meeting folder and row, captures `mic.capture.wav` and `computer.capture.wav`, and publishes levels about 10 times a second. Stop moves to `stopping`, converts both tracks to `mic.wav` and `computer.wav` (B4), then queues a **transcribe** job only. A disk-full writer stops the recording the same way, with the audio kept. From B4 review: the PyAudio callback only does `q.put((in_data, time.monotonic()))`; a writer thread per track calls `writer.write(data, now=t)` (disk I/O off the real-time thread; `now=` keeps placement right). The level loop checks `writer.disk_full`, `writer.error` and the 4 GiB size flag and stops the recording cleanly. Open the loopback at `min(2, channels)` first (an 8-channel loopback hits the 4 GiB WAV limit in about 93 minutes). Close both writers with the same `now` before converting. Optional fsync every 30–60 s on the writer thread.
- **Done when:** tests with `FakePyAudio`: no consent gives `CONSENT_REQUIRED` and opens no stream; a second start gives `ALREADY_RECORDING`; no loopback records the mic with a `NO_COMPUTER_AUDIO` warning; silent loopback stays in sync (padding); stop closes every stream and leaves only `mic.wav` and `computer.wav`; status goes `recording`, `stopping`, `transcribing`; `FakeAnthropic.messages.calls == []` after stop; a simulated `ENOSPC` ends the recording with `DISK_FULL` and keeps the audio.
- **Risks addressed:** consent, disk full, file size, no computer audio.

### B12. Whisper model download job
- **Status:** done 2026-11-29 (1152 tests total). `POST /models/whisper/{name}/download`; B13 calls `models.ensure_model(name, ctx, cancel_code="TRANSCRIPTION_INTERRUPTED")` inside the transcribe job (single-flight per model; a waiter shows `downloading_model`, reuses a failure it waited out, stops on cancel), then sets stage `loading_model`. Runtime dep `httpx2` declared (the backend must never import dev-only `httpx`). `tala/__init__.py` sets Hugging Face privacy defaults (telemetry off, no implicit token, `HF_HOME` under the data dir) before anything imports `huggingface_hub`. Manual check: a real `tiny` download (progress shape with hf_xet; error when the connection drops).
- **Depends on:** B9, B5.
- **Files:** `backend/tala/models.py`, `backend/tala/api/routes_models.py` (or the path v1.0 names), `backend/tests/test_models.py`.
- **Reuses:** the download hidden in `load_whisper` 362–392, made explicit.
- **Does:** models live in `<data dir>\models` (not the Hugging Face cache, so the packaged app finds them). Ready check with `local_files_only=True`. The download job reports percent by comparing the bytes in the target folder with the known model size. `MODEL_DOWNLOAD_FAILED` or `NO_INTERNET` on failure, with partial files removed. The transcription job calls the same "ensure model" step, so "Use base model" works when base isn't downloaded yet.
- **Done when:** tests with a patched `download_model`: ready and not-ready states; progress events rise; a connection error gives `NO_INTERNET` and leaves no partial folder; a second request while downloading returns the same job.
- **Risks addressed:** first-run model download, offline PCs.

### B13. Transcription job
- **Status:** done 2026-11-29 (1212 tests total). `make_transcribe_work(meeting_id, whisper_model, settings)`; route `POST /meetings/{id}/transcribe` (clears `error`; publishes `meeting.updated(transcribing)` before `submit`; on `MeetingBusy` writes nothing). Runner change (applies to B14): `JobRunner._finish` publishes `meeting.updated {meeting_id, status}` itself after marking done, so work functions must not publish it; a cancel only fails a job whose work returned `None`. Whisper text is sanitised (lone surrogates → `?`). A missing track file fails the whole job with a plain message (no partial transcripts).
- **Depends on:** B3, B5, B12.
- **Files:** `backend/tala/pipeline_transcribe.py`, routes for retry per v1.0, `backend/tests/test_transcribe_job.py`.
- **Reuses:** `transcribe_meeting` 588–629 (track list, silence check, echo removal, merge, errors).
- **Does:** per-track progress and word counts as events; raw segments saved per track, so "Try again" skips a track already done with the same model; writes `transcript.txt`, segments, talk time and the search entry; ends in `transcript_ready`. Errors: `WHISPER_OUT_OF_MEMORY` (track and percent, from `MemoryError` or a CTranslate2 "out of memory" error), `SILENT_RECORDING`, `NO_SPEECH`. The audio is never deleted. From B11 review: fill the seam in `tala/pipeline_transcribe.py` (`make_transcribe_work`, `on_transcribe_failed`); the work starts with `finish_captures(folder)` so Try again also converts capture files left by a failed save. From B9 review: check `ctx.cancelled` between Whisper segments and raise `JobError("TRANSCRIPTION_INTERRUPTED", ...)` on cancel; pass an int `percent`; use `submit(..., unless_busy=True)` for Try again. From B5 review: run `repair_wav_header` before `wav_has_sound`; ensure the model (B12) then `load_whisper(..., local_files_only=True)`; classify load errors with `is_out_of_memory` (track = first pending track, `percent: 0`); add `whisper_model` to the out-of-memory details; `TrackInfo.words` is the raw per-track count (before echo removal, per contract); the progress handler only publishes events and keeps in-memory state (no SQLite write per segment) and publishes only when the percent changes.
- **Done when:** tests with `FakeWhisperModel`: a full run ends `transcript_ready` with Me and Others segments that have end times; `fail_after` on the computer track ends `transcription_failed` with `track: others` and the percent, and the mic result is kept; a retry transcribes only the failed track; no Claude call happens (`calls == []`); progress events arrive at least every 10%.
- **Risks addressed:** long transcription, Whisper out of memory, summary only on request.

### B14. Summary job
- **Status:** done 2026-11-29 (1270 tests total). `POST /meetings/{id}/summary` checks not found → busy → state (incl. blank transcript) → API key, then `submit(unless_busy)`; the job itself writes `writing_summary` when it starts (a losing click changes nothing). Transcript sent to Claude = `format_transcript(get_segments())` (same text as `transcript.txt`); B15 GET transcript and B16 txt export use the same path. A reply that arrives during shutdown is still saved. `summary.md` is restored if the SQLite update fails. Shared constants: `jobs.SUMMARY_INTERRUPTED_MESSAGE` (B17), `summary.API_KEY_MISSING_MESSAGE`.
- **Depends on:** B6, B13.
- **Files:** `backend/tala/pipeline_summary.py`, routes per v1.0, `backend/tests/test_summary_job.py`.
- **Reuses:** `summarize_meeting` 632–642.
- **Does:** Generate and Regenerate summary on request only. Refused before queueing with `API_KEY_MISSING` or `MEETING_BUSY`, or when there is no transcript. `writing_summary` while running; writes `summary.md` (header plus body), the model and time; ends `done`. On failure the previous summary stays (status and fields per v1.0) and the reason is stored. From B9 review: queue with `submit(..., unless_busy=True)` so a double-click can't start two paid Claude calls (map `MeetingBusy` to `MEETING_BUSY`); on cancel raise `JobError("SUMMARY_INTERRUPTED", ...)`; write `summary.md` atomically (temp + replace). Treat a busy meeting status with no active job in `runner.active_job_for` as not busy (stale row after a failed `on_failed`). From B6 review: store only `code`, `message` and `details` from `SummaryError`; never `log.exception`, `exc_info=True`, `repr(e)` or a traceback for SDK errors (their `__cause__` holds request headers with `x-api-key`). Same rule for B7's 500 handler. Frontend (Phase 4): render `summary_markdown` with raw HTML turned off.
- **Done when:** tests with `FakeAnthropic`: one request makes exactly one call with transcript text only; a timeout gives `summary_failed` with `CLAUDE_TIMEOUT` and the transcript is untouched; a failed regenerate keeps the old `summary.md` and text byte for byte; no key gives `API_KEY_MISSING` and no job; the key string appears in no response, event, log or file.
- **Risks addressed:** summary only on click, Claude timeout, missing key, data kept after a failure.

### B15. Meetings API
- **Status:** done 2026-11-29 (1616 tests total). Delete (user decision): under `tala.api.locks.meeting_lock` (also held by Try again and Generate summary check-and-submit); folder identity by `(st_dev, st_ino)`; a folder shared with another row → rows only; verify link-free, directly under `config.allowed_roots()` (current + `past_output_folders`), name pattern; stage Tala's own files (`_OURS`, incl. captures and `.tmp`) into `.tala-deleting-<hex>` by rename (a lock moves everything back → `FILE_IN_USE`), delete rows, purge (clears read-only), `rmdir` the folder only if empty. B17: run the `_sweep` over every allowed root at start-up. Audio is served `Cache-Control: no-store`.
- **Depends on:** B3, B7.
- **Files:** `backend/tala/api/routes_meetings.py`, `backend/tests/test_api_meetings.py`.
- **Does:** list (newest first, `q` through FTS5, no paging), get, edit details (title, attendees, notes; the folder isn't renamed), delete (refused with `MEETING_BUSY` while recording or a job runs; otherwise removes the folder, rows and search entry), transcript, and audio with `Range` (Starlette's `FileResponse`) and `?token=`. From B11 review: a `stopping` or `transcribing` row with no live recording and no active job is not busy (delete and Try again allowed). User decision (2026-11-29): when a meeting folder also holds files Tala didn't create, delete removes the meeting and Tala's own files but keeps the user's files and the folder. From B3 review: delete trusts `folder_path` from the DB, so before removing anything confirm the resolved folder sits directly under the output root and holds Tala's files; order is rename, then rows, then files. Reject lone surrogates and over-limit fields (title 200, attendees 2,000, notes 20,000) with `VALIDATION_ERROR` before storage. Map storage contract objects to JSON in `api/schemas.py` (pydantic response models); `files`, `size_bytes`, `active_job_id` and `summary_model_label` are computed at request time.
- **Done when:** tests seed the DB in `tmp_path`: search hits each field; edit updates search; delete removes the folder and everything else; delete during a running job is refused and removes nothing; a file locked by Windows gives a plain error, not a 500; a `Range` request returns 206 with the right bytes; unknown ids give `NOT_FOUND`.
- **Risks addressed:** large files (range streaming), data loss on delete.

### B16. Export
- **Status:** done 2026-11-29 (1719 tests total). `GET /meetings/{id}/export?format=md|docx|txt` (RFC 5987 file name, `no-store`); `POST .../export/save` writes both files or neither (built before `meeting_lock`). Parser keeps nesting, list numbers and table words; strips XML-illegal characters. `safe_name` strips DEL and bidi controls. One `summary.DISCLAIMER`.
- **Depends on:** B14, B15.
- **Files:** `backend/tala/export.py`, the export route, `backend/tests/test_export.py`.
- **Does:** Markdown (`summary.md` as is), plain text (summary without Markdown, then the transcript), Word (`python-docx`, built from the fixed summary sections: headings, bullets, the action-item table). "Save to the meeting folder" per the user's answer. **PDF is made by Electron** (`printToPDF`) in Phase 4/5: a frontend task, not here.
- **Done when:** tests: each format downloads with a Windows-safe file name; the `.docx` opens with `python-docx` and has the Overview heading and the action-item table; the `.txt` has no `#`, `|` or `**`; exporting a meeting without a summary gives the v1.0 error.
- **Risks addressed:** none new; keeps everything local.

### B17. Crash recovery at start-up
- **Status:** done 2026-11-29 (1783 tests total). `recovery.recover()` runs in the lifespan before serving. It skips when the database is locked (> 2 s) or a recording is claimed. `recording`/`stopping` → headers repaired only (no conversion; Transcribe now converts) → `transcription_failed` / `RECORDING_INTERRUPTED {recorded_s}` (0 only when no audio exists: "nothing to transcribe, delete" copy); `ended_at` = start + recorded. `transcribing` → `TRANSCRIPTION_INTERRUPTED`, unfinished tracks reset. `writing_summary` → `SUMMARY_INTERRUPTED`, old summary kept. Shared file rules in `tala/meeting_files.py`. Start-up stays fast.
- **Depends on:** B11, B13, B14.
- **Files:** `backend/tala/recovery.py`, `backend/tests/test_recovery.py`.
- **Does:** at start-up, meetings in `recording` or `stopping` get their capture files repaired (B4) and converted, then become `transcription_failed` with `RECORDING_INTERRUPTED`; `transcribing` becomes `transcription_failed`; `writing_summary` goes back as a failed summary with the old summary kept. Nothing restarts on its own. From B11 review: use `finish_captures(folder)` for `recording` and `stopping` meetings; a meeting left in `transcribing` with no job (runner stopped during shutdown, WAVs already converted) becomes `transcription_failed` with `TRANSCRIPTION_INTERRUPTED`. From B4 review: delete stale `*.wav.tmp` files, and catch any exception per meeting (not only `ValueError`) so start-up can't crash-loop.
- **Done when:** tests build each leftover state in `tmp_path` (including a capture WAV with zeroed header sizes) and check the resulting status, files and plain message; no job is queued; no Claude call.
- **Risks addressed:** WAV crash recovery, no automatic summary.

### B18. Packaging readiness (just enough for Phase 5)
- **Status:** done 2026-11-29 (1822 default + 11 `slow` tests, 1 strict xfail: Ctrl+Break skips the shutdown order, dev only). Review fixes: `SO_EXCLUSIVEADDRUSE`; one 22 s shutdown budget (recorder ≤ 20 s, workers share the rest) plus uvicorn's 3 s graceful wait, inside Electron's 30 s; the lifespan waits for a shutdown already running; `SafeFormatter` ignores cached tracebacks; sys/thread/unraisable hooks log the type only; unusable data folder, log file or stdout → one line, exit 3. Real-subprocess tests are marked `slow` (deselected by default; run `pytest -m slow` in the gates). Contract §1: the backend picks the port (`--port 0`) and prints `TALA_PORT=<n>`.
- **Depends on:** B7, B11.
- **Files:** `backend/tala/__main__.py`, `backend/tests/test_main.py`.
- **Does:** `python -m tala --port <n>` runs uvicorn on `127.0.0.1` only, with the access log off. From B7 review: B18 also owns logging: a rotating handler at `data_dir()/logs/tala.log` (as `docs/architecture.md` promises) and a uvicorn `log_config` that uses it, so Tala's request lines and the 500 lines are kept; no handler ever logs a traceback for SDK errors. Reads the token and origin from the environment and refuses to start without a token. `POST /shutdown` stops a running recording safely, then exits. Phase 6 (from B5 review): the PyInstaller bundle must include `faster_whisper/assets/silero_vad_v6.onnx` and onnxruntime (`vad_filter=True` needs them), and the CUDA DLLs question (cuBLAS) is decided there; until then the CUDA warm-up falls back to CPU. When stdin closes (Electron died), it shuts down the same way. From B9 review: uvicorn waits for open connections (Electron's `/events` stream) before lifespan shutdown, so `/shutdown` and the stdin watcher must run, in order: stop the sound check and recording (files closed, transcribe job queued), close the event hub (ends SSE streams), `runner.shutdown(wait=True, timeout≈5)`, then `server.should_exit = True`; use B9's shutdown helper. A `submit` `RuntimeError` during stop means "leave the meeting for start-up recovery". Phase 5: Electron picks the port, sets the variables, spawns the process, polls `/health`, and calls `/shutdown` on quit. From B17 review: Electron must hold `app.requestSingleInstanceLock()` so a second backend can't run start-up recovery over a live one (recovery also skips when the database is busy or a recording is claimed). Phase 5 must load the renderer from a custom protocol (for example `app://tala`), not `file://`: a `file://` page sends `Origin: null`, which the backend refuses by design.
- **Done when:** tests: the host is always `127.0.0.1` (a `--host` option doesn't exist); a missing token exits with a plain message; `/shutdown` during a fake recording leaves both WAV files closed and converted; `uvicorn tala.api.app:create_app --factory --host 127.0.0.1 --no-access-log` also runs for development.
- **Risks addressed:** orphaned backend, half-written files on quit.

---

## Gates

### Q1. QA: automated suites and the manual checklist
- **Owner:** `qa-tester`. **Depends on:** B1–B18.
- **Files:** `backend/tests/test_contract_routes.py`, `docs/testing.md`.
- **Done when:**
  - a route test checks that every contract v1.0 path, method and status code exists (contract §6.4);
  - rule tests exist and pass: consent, no Claude call before Generate, text only to Claude, key never leaked, audio and transcript kept after each failure, no "minutes" in `backend/`;
  - the whole suite passes twice in random order with the network blocked;
  - `docs/testing.md` has the manual Windows checklist: a real Teams or Zoom call with headphones and with speakers (echo removal); microphone access turned off in Windows; no output device and a headset switched mid-call; GPU and CPU; a one-hour recording (about 115 MB per track); killing the backend mid-recording, then restarting; a nearly full disk; Generate summary offline and without a key; recording while another meeting transcribes (listen for dropouts); "Use base model" after an out-of-memory failure.

### R1. Review: privacy rules and contract check
- **Owner:** `code-reviewer`. **Depends on:** Q1.
- **Done when:** `tala-contract-check` reports "Contract OK" for `backend/` (the frontend side waits for Phase 4); the privacy review confirms: binds to `127.0.0.1` only, no CORS wildcard or `null`, the key only read from the env and never logged, returned or written, `?token=` never logged, no audio sent anywhere, Claude called only from the summary route, consent enforced; every blocker fixed by `backend-dev` and re-checked.

### D1. Docs: README and CHANGELOG
- **Owner:** `docs-writer`. **Depends on:** R1.
- **Files:** `README.md` (backend section), `CHANGELOG.md`.
- **Done when:** a new reader can follow the README to create the venv, install, set `ANTHROPIC_API_KEY` and `TALA_SESSION_TOKEN`, run the backend and run the tests; the CHANGELOG has a Phase 3 entry; wording follows `tala-ui-copy` ("summary", never "minutes").

## Risks this plan carries

| Risk | Where it's handled |
|---|---|
| Blocked microphone not detected (policy, driver silence) | B10 registry check; Q1 manual check |
| WAV header lost in a crash | B4 repair, B17 recovery |
| 480 MB per track per 42 min at native rate | B4 conversion, B11 `stopping` |
| Long CPU transcription | B9 separate workers, B13 progress, retry skips done tracks |
| Whisper out of memory | B13 error with track and percent; B12 makes "Use base model" work |
| Missing or invalid key, offline, timeout | B6 mapping, B14 job, B8 status |
| Recording while transcribing (CPU contention) | Q1 manual check; revisit only if dropouts are heard |
| Token or key in logs | B7, B6, R1 |
| Consent | B11 test, R1 |
