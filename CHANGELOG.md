# Changelog

All notable changes to Tala. This file follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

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
