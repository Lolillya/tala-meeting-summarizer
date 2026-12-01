# Changelog

All notable changes to Tala. This file follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased: Phase 5 integration (in progress, 2026-12-01)

Electron now starts and stops the backend. The screens still run on placeholder data until the real API client lands, so the records, meetings and summaries you see in the app are not real yet.

### Added

- Tala starts its own backend. It shows "Tala is starting..." until the backend answers, for up to a minute. If the backend can't start, it shows "Tala isn't ready" with a plain reason, **Try again** and **Quit**. Your meetings are not touched.
- Closing the window or quitting during a recording asks "Tala is recording", with **Stop and quit** and **Keep recording**. **Stop and quit** saves the audio first.
- Quitting stops the backend. If it doesn't stop within 30 seconds, Tala ends it along with any child process.
- Only one Tala runs at a time. Opening Tala again brings the open window to the front.
- User guide for non-technical users (`docs/user-guide.md`).
- Developer setup in `README.md`: `npm run dev` starts the backend from `backend\.venv`, and the `TALA_NO_BACKEND` and `TALA_BACKEND_MODULE` switches.
- A test-only backend entry (`backend/tests/e2e_server.py`) with faked audio, Whisper and Claude, for end-to-end tests. It is never packaged.
- API contract v1.2 (`docs/api-contract.md`), with the Phase 5 decisions.

### Changed

- The output folder must be a full drive-letter path, like `C:\Users\you\Documents`. Network paths (`\\server\share`) and device paths are refused with "Tala needs a full folder path, like C:\Users\you\Documents." A saved network folder falls back to the default folder.
- The summary timeout message reads "Claude didn't answer within 3 minutes".

### Security and privacy

- The folder check runs before Tala touches the disk, so a network path never makes Windows try to sign in to a server.
- Each launch of Tala makes a new session token. The backend answers only the app that started it.
- The app loads from its own `app://tala` address, not from a file path. The backend refuses requests from any other origin.
- Only one backend runs at a time, so a second Tala can't run start-up recovery over the files of a live one.

### Not done yet

- The screens still use the placeholder API in `frontend/src/api/`. The real API client (F2) is not in yet.
- Export files, PDF export, **Open folder**, the folder picker and notifications still wait for the Electron IPC work (F3).
- The real-backend end-to-end test (F4b) is not written yet.
- The manual Phase 5 checks on a real PC (`docs/testing.md`) have not been run yet.

## Phase 3: backend (2026-11-29)

The local service that does the work. It runs on `127.0.0.1` and has no screens of its own. It is ready for the frontend (Phase 4) and for Electron to start it (Phase 5). The user has not reviewed this phase yet.

### Added

- Record your microphone and computer audio as two separate tracks. Recording starts only after the consent box is ticked, and it can be stopped at any time.
- Refuse to start, with a plain reason, when Windows is blocking the microphone. When no computer audio device is found, record the microphone only and warn that Others won't appear in the transcript.
- Sound check that shows live levels for both tracks without saving anything.
- Transcribe each track on this PC with Whisper. Progress is reported as a percentage. Trying again skips the track that already worked.
- Download a Whisper model on request, or the first time a transcript needs it. "Use base model" works when the chosen model fails.
- Write a summary only when you ask for one. Generate summary and Regenerate summary are the only ways Claude is called. A failed summary keeps the previous one.
- Meetings API: list and search, edit the title, attendees and notes, delete a meeting, read the transcript, and stream the audio.
- Export a summary as Markdown, plain text or Word (`.docx`), or save those files to the meeting folder.
- Recover after a crash or restart. Unfinished recordings are repaired and marked as failed. Tala never starts a summary on its own.
- Settings and status endpoints, including the output folder and the Whisper model.
- Live progress updates over an event stream, for the frontend.
- `python -m tala --port 0` starts the backend and prints `TALA_PORT=<n>` when it is ready. A shutdown request or closed stdin stops it safely, saving any recording first.

### Security/privacy

- Only the transcript text goes to Claude. Claude is called only from the summary action, and the API address is fixed to `https://api.anthropic.com`.
- The Claude API key is read from the `ANTHROPIC_API_KEY` environment variable. Tala never stores, logs or returns it.
- Every request needs a session token. The token is accepted in the query string only for audio playback, and never appears in logs.
- The backend accepts requests from one origin only (`TALA_ALLOWED_ORIGIN`). It listens on `127.0.0.1` only.
- Logs hold no tokens, query strings, transcript text or tracebacks.
- Hugging Face telemetry is off, and no Hugging Face token is sent.
- Recording is refused unless the consent step is confirmed.
- Audio and transcripts are kept when a step fails.

## Phase 2: screen designs (2026-11-28)

### Added

- 25 screens in light and dark, covering recording, processing, meetings, settings and first run. Exports are in `docs/designs/`.

## Phase 1: design system (2026-11-28)

### Added

- Design tokens in `design-system/tokens.json`, with generated colour rules and CSS variables.
- The pen.dev design file with the core components and Guidelines.
