# Changelog

All notable changes to Tala. This file follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## 0.1.0: first release (date set when published)

The first Windows installer for Tala. It records, transcribes and summarizes your meetings on one PC. The features are the ones built in Phases 3 to 5; see the Phase 5 entry below for the details.

### Added

- **Tala Setup 0.1.0.exe**, a Windows installer. It installs for the current user only, with no admin prompt, and adds a **Tala** Start-menu shortcut. Tala opens when the install finishes.
- Install, SmartScreen and uninstall steps in `README.md` and `docs/user-guide.md`, and a note on mapped network drives for meeting folders.
- `LICENSE` (MIT) and `THIRD_PARTY_NOTICES.md`, next to `Tala.exe`.
- Source archives for the GPL and LGPL components are attached to each release.
- A release workflow. A `v*` tag builds and tests the installer and creates a **draft** GitHub release with it attached. The release is published by hand.

### Changed

- Uninstalling keeps your data. It never deletes `Documents\Meeting Notes` (or your chosen folder), `%LOCALAPPDATA%\Tala` or `%APPDATA%\Tala`.
- From 0.1.0 on, the stored formats are released: the meeting database, `settings.json` and the meeting folder layout. Later changes to the database come as numbered migrations.

### Known limits

- CPU only. Transcription doesn't use a graphics card yet.
- Unsigned. Windows SmartScreen shows **Windows protected your PC** the first time. Choose **More info**, then **Run anyway**.
- No automatic updates. New versions come from the GitHub Releases page.
- Windows 10 or 11, 64-bit. The first run needs internet once, to download the Whisper model.

### Security and privacy

- Audio stays on this PC. Only transcript text goes to Claude, and only after you press **Generate summary**.
- The installer contains no API key. Tala still reads your key from `ANTHROPIC_API_KEY`.

## Unreleased: Phase 5 integration (features built, real-PC check pending, 2026-12-01)

Electron starts and stops the backend, and the screens use the real backend. Recording, transcribing, summarizing, export, **Open folder**, the folder picker and notifications all run through the app. What remains is the manual check on a real PC.

### Added

- **Export** on a meeting: Markdown (**Markdown (.md)**), Word (**Word document (.docx)**), **PDF** and **Plain text (.txt)**. Each opens a Save dialog. **Cancel** saves nothing.
- **PDF** writes the summary as it looks on screen, always in light colours, with no sidebar, tabs or buttons. It is named like the other exports (date, time and title).
- **Save to the meeting folder** writes `summary.docx` and `summary.txt` next to `summary.md`.
- **Open folder** (in the **Files** section of the side panel, and in the **More actions** menu). Tala finds the meeting's folder itself. It opens only an existing folder on a drive letter. If the folder is gone, Tala says "Tala can't find this meeting's folder. It may have been moved or deleted."
- **Change** in **Settings** opens a folder picker. The chosen folder is checked like a typed one.
- Desktop notifications when a transcript or summary is ready while Tala is in the background: **Transcript ready** or **Summary ready**, with the meeting title only (never transcript text). Clicking one opens the meeting.

- The screens call the real backend. They share one live event stream. After a reconnect, Tala catches up on anything it missed.
- Audio plays from the backend on the **Audio** tab of a meeting.
- A full-flow end-to-end test (`e2e/tests/full-flow.spec.ts`): record, stop, **Transcript ready**, then **Generate summary** on the real backend. It uses fake audio, Whisper and Claude, and it checks that no transcript reaches Claude before the click.
- `npm run build:e2e` builds the test-only app with placeholder screens. `npm run build:check` builds the normal app and fails if it contains any of that test code.
- Tala starts its own backend. It shows "Tala is starting…" until the backend answers, for up to a minute. If the backend can't start, it shows "Tala isn't ready" with a plain reason, **Try again** and **Quit**. Your meetings are not touched.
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
- The start-up screens match the design. "Tala is starting…" has a progress bar and the words "This can take up to a minute the first time." "Tala isn't ready" shows "Your meetings on this PC are safe." with **Try again** and **Quit**.

### Security and privacy

- The app's Content Security Policy allows connections to 127.0.0.1 only.
- The test-only build and its placeholder screens never ship in a normal build (`npm run build:check`).
- The folder check runs before Tala touches the disk, so a network path never makes Windows try to sign in to a server.
- Each launch of Tala makes a new session token. The backend answers only the app that started it.
- The app loads from its own `app://tala` address, not from a file path. The backend refuses requests from any other origin.
- Only one backend runs at a time, so a second Tala can't run start-up recovery over the files of a live one.

### Not done yet

- The manual Phase 5 checks on a real PC (`docs/testing.md`) have not been run yet. They include opening an exported PDF, and a real Windows notification from the installed build (Phase 6).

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
