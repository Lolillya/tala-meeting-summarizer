# Phase 5 plan: integration

> **Goal:** Electron starts and stops the backend, the screens talk to it over HTTP and Server-Sent Events, and one end-to-end test proves the whole flow: consent, record, stop, transcribing, transcript ready, **Generate summary**, summary visible.
> **Author:** `architect`, 2026-12-01. **Inputs:** `.claude/CLAUDE.md`, `docs/api-contract.md` v1.1, `docs/packaging-notes.md`, `docs/architecture.md`, `docs/plans/phase-3-backend.md`, the "Phase 5" notes in `frontend/src/` (listed under F2 and F3), `backend/tests/fakes/`, `e2e/`.

## Where we are (2026-12-01)

- **F1** is being built by `frontend-dev`.
- **F5a** and **F4a** are built by `backend-dev`, waiting for review (Q, R, commit).
- **A1** is done: contract v1.2 and `docs/architecture.md` (2026-12-01).
- **F5b** may start now (A1 is done). F2 waits for F1.

## User decisions (2026-12-01)

1. **PDF export** is the summary as shown on screen, always in the light theme, with no app chrome (sidebar, tabs, buttons). Electron makes it (F3).
2. **Open folder:** no "under the output folder" check. Electron main resolves `folder_path` by meeting id itself and opens only an existing directory with a drive-letter path. The renderer never chooses the path (F3).
3. **One real Claude call** in the manual Phase 5 check is OK (Q gate, below).
4. **Timeout message** says "3 minutes" (full word), as in the design (F5b). The lead adds that exception to `tala-ui-copy`.

## Definition of done for Phase 5

1. `npm run dev` and the built app start the real backend, show "Tala is starting…" until `/health` answers, and stop it on quit. No `python.exe` is left running after quit, after a crash of the window, or after Task Manager ends Electron.
2. The running app has no fake API. The fakes and `?scenario=` exist only in a build made with `VITE_TALA_SCENARIOS=1`. A check fails the normal build if any scenario code ships.
3. The Playwright test `e2e/tests/full-flow.spec.ts` passes. It uses the real backend with faked audio, Whisper and Claude, a temporary data folder and a temporary output folder. The existing placeholder suite still passes with `TALA_NO_BACKEND=1`.
4. Vitest, `pytest` (default and `-m slow`), `ruff`, `pyright`, `tsc` and `eslint` all pass. `tala-contract-check` reports "Contract OK" for **both** sides.
5. The user has run the Phase 5 lines of `docs/testing.md` once on their own PC with a real call and a real key. `README.md`, `docs/user-guide.md` (new) and `CHANGELOG.md` are current. The user has reviewed the phase.

## Order

```
 F1 Electron starts/stops backend (frontend-dev, in progress)      F5a output folder: drive-letter only (backend-dev)  ┐
  │                                                                F4a e2e fake-backend entry (backend-dev)             │ may start now
  │                                                                A1 contract v1.2 + architecture.md (architect)       ┘
  ▼
 F2 real API client + scenario gate (frontend-dev; needs F1, A1)
  ▼
 F3 Electron IPC seams: export, PDF, open folder, folder picker, notifications (frontend-dev; needs F2)
  ▼
 F4b Playwright e2e on the fake backend (qa-tester; needs F2, F4a)

 Every feature then goes: Q (qa-tester) ──▶ R (code-reviewer "OK to commit") ──▶ lead commits, split by concern ──▶ D (docs-writer)
```

`frontend-dev` owns F1, F2 and F3 in that order. They touch the same files (`src/main/index.ts`, `src/preload/index.ts`, `src/api/`), so they run one after the other.

## Ground rules for every task

- **Owners edit only their own folders:** `frontend-dev` edits `frontend/`, `backend-dev` edits `backend/`, `qa-tester` edits `e2e/` and the test files and `docs/testing.md`, `docs-writer` edits `README.md`, `docs/user-guide.md` and `CHANGELOG.md`, and `architect` edits `docs/api-contract.md` and `docs/architecture.md`.
- **No new dependency.** The SSE reader is a small `fetch` + `ReadableStream` parser. The contract only says "such as `@microsoft/fetch-event-source`", and Tala controls both ends of a fixed format: one `event:` line plus one `data:` line, and `:` comment lines. If a task needs a package, it asks `architect` first.
- **Wording:** "summary" in every name and string, never "minutes". New UI copy follows `tala-ui-copy`.
- **Summary only on request.** No code path calls `POST /meetings/{id}/summary` except the Generate summary, Try again, Regenerate summary and Meetings-row buttons.
- **Dev-only switches** (`TALA_NO_BACKEND`, `TALA_BACKEND_MODULE`, `VITE_TALA_SCENARIOS`, `tala:dev-resize`) do nothing when `app.isPackaged`. Each one has a test or a check that proves this.

---

## F1. Electron starts and stops the backend

- **Status:** being built by `frontend-dev`. Not re-planned here.
- **Owner:** `frontend-dev`. **Depends on:** none.
- **Scope:**
  - Spawn `backend/.venv/Scripts/python.exe -m tala --port 0` (unpackaged) or `resources/backend/tala-backend.exe` (packaged).
  - Pass a new session token and `TALA_ALLOWED_ORIGIN`.
  - Read `TALA_PORT=`, poll `/health` for 60 s, and hold the single-instance lock.
  - Load the renderer from the `app://tala` protocol instead of `file://`.
  - The preload exposes `tala.backend()`, `onBackendState` and `retryBackend`, which give `{baseUrl, token}`.
  - Show a "Tala is starting…" gate.
  - On quit: ask first if a recording is running, `POST /shutdown`, wait 30 s, then kill.
  - Dev-only switches: `TALA_NO_BACKEND=1` (placeholder e2e suite) and `TALA_BACKEND_MODULE` (lets e2e run a backend module with fakes).
- **Two things F1 must also cover** (found while planning; they belong to F1's code):
  - **Dev server origin.** Under `npm run dev` the page is `http://localhost:<vite port>`, not `app://tala`. `TALA_ALLOWED_ORIGIN` must then be the dev server's origin, or every request fails CORS.
  - **Process tree kill.** A Windows venv's `Scripts\python.exe` is a launcher that starts the real `python.exe` as a **child**. `child.kill()` ends only the launcher. After the 30 s wait, kill the whole tree (`taskkill /PID <pid> /T /F`). stdin end-of-file still reaches the grandchild, because the pipe is inherited.
- **Gates:** Q-F1, R-F1, commit, D-F1 (below).

## F2. Real API client, and fakes behind a build-time gate

- **Owner:** `frontend-dev`. **Depends on:** F1, A1.
- **Inputs:** `frontend/src/api/{tala,meetings,processing,meeting,settings}-api.ts` and their `*-types.ts`, `docs/api-contract.md` §1–§5, and the seams already promised in code:
  - `settings-api.ts`: `getSettings` copies **only the six `Settings` fields** out of the reply, so a stray field never reaches state, logs or storage.
  - `meeting-types.ts` `MeetingSettings`: `claude_model_label` comes from `GET /settings/options` (the `claude_models` entry whose `id` is `claude_model`). The raw id is never shown.
  - `meeting-types.ts` `AudioPlayback`: two `<audio>` elements on `GET /meetings/{id}/audio/{me|others}?token=`, kept in step.
    - `release()` pauses, sets `src` to empty and calls `load()`. This frees the file handles so Windows can delete the files, and a later play picks up the same position.
    - `dispose()` stops for good.
    - The fake's clock player (`fake-meeting-api.ts` `createFakePlayback`) stays for scenarios only.
  - `settings-api.ts` header: a backend error body becomes `ApiError` (code, message, details). An unreachable backend becomes a plain `Error`. The screens already show "Tala isn't responding...".
  - `first-run.ts` `shouldShowFirstRun`: scenario handling exists only in the gated build.
  - `App.tsx` `createFakes`: replace it with real clients. The fakes stay behind the gate.
- **Files:**
  - `frontend/src/api/http/` (new): `client.ts` (fetch with Bearer token, error mapping), `events.ts` (the one SSE stream), one file per interface.
  - `frontend/src/api/index.ts`, `frontend/src/renderer/App.tsx`, `frontend/src/renderer/index.html` (CSP).
  - `frontend/scripts/check-no-scenarios.mjs` (new), `frontend/package.json` (`build:check` script).
- **Does:**
  - **One SSE connection for the whole app.** Every client subscribes to it; none opens its own stream. Chromium allows 6 HTTP/1.1 connections per host, so 5 streams plus audio range requests would stall normal requests.
  - The reader ignores `:` lines and empty event names. It reconnects with a backoff from 1 s up to 5 s. After a reconnect it refetches `GET /recordings/current`, `GET /jobs` and the meeting on screen (contract §5).
  - Base URL and token come from `tala.backend()`. On `onBackendState` (a restart through `retryBackend`), the clients take the new URL and token and refetch.
  - CSP adds `connect-src 'self' http://127.0.0.1:*` and `media-src 'self' http://127.0.0.1:*`. The port is only known at run time, so it can't go in a meta tag.
  - **Gate:**
    - The fakes, the scenario switch and the `?scenario=` parsing load only through `if (import.meta.env.VITE_TALA_SCENARIOS === '1') await import(...)`, so Vite drops them from a normal build.
    - `TALA_NO_BACKEND=1` needs the gated build.
    - The packaged app ignores both switches.
  - **Packaging check:** `check-no-scenarios.mjs` runs after a normal `npm run build`. It fails if `frontend/out/` contains `scenario` or a fake-only string (`Weekly product sync`, `first-run-welcome`, `createFake`; not `Maria Santos`, which is real placeholder copy in the Attendees box), or if `out/renderer/assets` holds more than one `.js` file (the scenario chunk). Wire it into `npm run build:check` so Phase 6 runs it before electron-builder.
- **Done when:**
  - Vitest covers each HTTP client against a stubbed `fetch`:
    - the Bearer header is on every call except `/health`;
    - `?token=` is used only on the audio URL;
    - an error body becomes `ApiError` with `details.fields`, and a network failure becomes a plain `Error`;
    - the settings reply with an extra field yields exactly six keys;
    - the model label comes from the options.
  - Vitest covers the SSE parser: split chunks, CRLF, comments, unknown events, and reconnect followed by a refetch.
  - `release()` empties both `src` values.
  - The normal build passes `build:check`, and a gated build fails it (proves the check works).
  - The placeholder e2e suite passes on the gated build with `TALA_NO_BACKEND=1`.
  - `tala-contract-check`: frontend OK.

## F3. Electron IPC seams

- **Owner:** `frontend-dev`. **Depends on:** F2.
- **Inputs:** `meeting-api.ts` (`exportMeeting`, `openFolder` comments), `settings-model.ts` (folder picker comment), `processing-model.ts` (the footer promises notifications), and the existing `isAppUrl` sender check in `src/main/index.ts`.
- **Files:** `frontend/src/main/` (one module per seam is fine), `frontend/src/preload/index.ts`, and the matching HTTP clients from F2.
- **Does.** Every handler first checks that the sender is the app's own page. The renderer never passes a file path.
  - **Export md, docx, txt** (`tala:export`, input `{meetingId, format}`):
    - Main fetches `GET /meetings/{id}/export?format=` with the token.
    - It takes **only the basename** of the `Content-Disposition` file name (RFC 5987 `filename*` first) and strips anything Windows refuses.
    - It opens `dialog.showSaveDialog` with that as `defaultPath` in Documents, and writes the bytes where the user picks.
    - It returns the saved file name, or `null` if the user cancels.
  - **Export PDF** (`tala:export-pdf`, input `{meetingId}`): (as built) loads `?print=<id>` in a hidden window and runs `printToPDF` there. That page shows only the summary article, as on screen, **always in the light theme** (also when the app runs dark), with no app chrome: no sidebar, tabs or buttons (user decision 1). The save dialog and the file name work as for the other formats (title from `GET /meetings/{id}`). Nothing is sent to the backend.
  - **Open folder by meeting id** (`tala:open-folder`, input `{meetingId}`):
    - Main reads `folder_path` itself from `GET /meetings/{id}`.
    - It checks that the path is a drive-letter path (`^[A-Za-z]:[\\/]`, which rules out UNC and device paths) and an existing **directory** (`fs.stat`).
    - Only then does it call `shell.openPath`.
    - **User decision 2:** no "under the current output folder" check. Meetings keep their folder when the output folder changes (contract §3), so that check would break Open folder for older meetings. The renderer can't choose the path, and a directory can't be run.
  - **Folder picker** (`tala:pick-folder`): returns `dialog.showOpenDialog({properties: ['openDirectory', 'createDirectory']})`'s first path, or `null`. The renderer then calls `PATCH /settings`, and the backend validates it (F5a).
  - **Notifications** (`tala:notify`, input `{kind: 'transcript' | 'summary', meetingId}`):
    - The renderer calls it on `job.done` for `transcribe` and `summary`, but only when the window isn't focused.
    - Main writes the text itself, in `tala-ui-copy` voice, with the meeting title from the backend.
    - Clicking the notification focuses the window.
    - The renderer's `notifications` permission stays denied.
- **Done when:**
  - Unit tests in main, with a mocked `dialog`, `shell` and `fetch`:
    - a `Content-Disposition` of `..\..\evil.exe` or `C:\x\y.md` gives a basename only;
    - cancel returns `null` and writes nothing;
    - open-folder refuses `\\host\share\x`, `\\?\C:\x`, a file, and a missing folder, and calls `openPath` only for a directory;
    - each handler ignores a sender that isn't the app page;
    - the picker returns exactly what the dialog gave.
  - The PDF opens and shows Overview and the action-item table, in the light theme while the app is dark, with no sidebar, tabs or buttons.

## F4. End-to-end test on a fake backend

### F4a. Test-only backend entry
- **Status:** built by `backend-dev` (2026-12-01), waiting for review (Q-F4a, R-F4a, commit).
- **Owner:** `backend-dev`. **Depends on:** none.
- **Files:** `backend/tests/e2e_server.py`, `backend/tests/test_e2e_server.py`.
- **Reuses:** `tests/fakes/audio.py`, `whisper.py`, `claude.py`, the patch points from `tala-test-mocks`, and `tala.__main__.main()`.
- **Does:** Electron runs it as `python -m tests.e2e_server --port 0`, with `TALA_BACKEND_MODULE=tests.e2e_server` and cwd `backend/`. Before it calls `main()`, it:
  1. **Refuses to start unless `TALA_DATA_DIR` is set and lies under the system temp folder.** It seeds `<data dir>/settings.json` with `output_folder` set to a temp folder. Otherwise the first recording would create `Documents\Meeting Notes`.
  2. Patches `pyaudiowpatch.PyAudio` with `FakePyAudio`. A daemon pump thread pushes non-silent chunks (amplitude about 3000) into every active, unclosed `FakeStream` at real-time pace, so levels move and `wav_has_sound` passes.
  3. Patches `devices.mic_blocked_by_windows` to return `False`, so a dev PC with mic access turned off still passes.
  4. Patches `faster_whisper.WhisperModel` with a `FakeWhisperModel` whose segments fit a few seconds of audio (`mic.wav`: 0.2–1.5 s, `computer.wav`: 1.6–3.0 s). It makes the model "ready" the same way the unit tests do: either a dummy `model.bin` in the temp models folder or a patched `ensure_model`.
  5. Patches `anthropic.Anthropic` with `FakeAnthropic` (its `SUMMARY_MD` starts with `## Overview`).
  6. Installs a `socket.connect` guard that allows only `127.0.0.1`, so a missed patch fails instead of reaching the network.
- **Done when:** `test_e2e_server.py` runs the module in a subprocess (marked `slow`) and checks the full flow:
  - it prints `TALA_PORT=`;
  - consent, start, wait, stop leads to `transcript_ready`;
  - `POST /summary` leads to `done`, with `## Overview` in the summary;
  - nothing is written outside the temp folders;
  - it exits 2 when `TALA_DATA_DIR` is missing or outside the temp folder.

### F4b. Playwright: record, stop, summary appears
- **Owner:** `qa-tester`. **Depends on:** F2, F4a. F3 isn't needed.
- **Files:** `e2e/tests/full-flow.spec.ts`, its own launch helper (as in `backend-lifecycle.spec.ts`).
- **Does:**
  - Launches the **gated** build with `TALA_BACKEND_MODULE=tests.e2e_server`, a temp `TALA_DATA_DIR`, a dummy `ANTHROPIC_API_KEY` and a temp Electron user-data folder, so the first-run flag and localStorage start clean.
  - Marks First run done (or walks it in a separate test) and then:
    1. Record screen: the start button is disabled until the **consent checkbox** is ticked. Tick it and start.
    2. Check "Tala is recording", the live timer and moving Me/Others levels.
    3. Stop. Check "Saving audio", then Processing shows "Transcribing" with a percent.
    4. Check that the meeting reaches **Transcript ready**. The neutral pill shows, there is no summary text yet, and the Generate summary button shows.
    5. Press **Generate summary**. Check "Writing summary".
    6. Check that the **summary is visible**, that its first heading is "Overview", and that "Claude Sonnet 5.5" is shown, not the raw id.
    7. Check that the Meetings list shows the meeting with the Done status.
  - After the run: the temp output folder holds `mic.wav`, `computer.wav`, `transcript.txt` and `summary.md`. The real `Documents\Meeting Notes` wasn't touched (its modified time is unchanged). Quitting leaves no `python.exe` started by the test.
  - Also moves the placeholder suite onto the gated build with `TALA_NO_BACKEND=1` (helpers load `app://tala/...?scenario=`, F1).
- **Done when:** the spec passes three runs in a row. The "no summary before the click" check holds: the fake Claude call count is `0` at Transcript ready, read through a test-only `GET` in `e2e_server.py` or from the absence of `summary.md` in the temp folder.

## F5. Backend and contract follow-ups

### F5a. Output folder: drive-letter paths only
- **Status:** built by `backend-dev` (2026-12-01), waiting for review (Q-F5a, R-F5a, commit). Contract v1.2 §3 describes it.
- **Owner:** `backend-dev`. **Depends on:** none.
- **Files:** `backend/tala/config.py` (`validate_output_folder`), `backend/tests/test_config.py`, `backend/tests/test_api_settings.py`.
- **Does:**
  - Refuse any path that doesn't match `^[A-Za-z]:[\\/]` with the existing "Tala needs a full folder path, like C:\Users\you\Documents." message. The check runs **before** any filesystem call: `is_dir()` on `\\host\share` makes Windows try to sign in to that host, which can leak an NTLM hash.
  - The shared validator also applies to a stored value in `load_settings`, so an old UNC value falls back to the default folder.
- **Done when:** tests with `\\host\share\x`, `//host/share/x`, `\\?\C:\x`, `\\.\C:\x` and `C:relative` each give `VALIDATION_ERROR` on `details.fields.output_folder`, and a spy on `Path.is_dir` and `os.stat` shows no filesystem call. `C:\` and `D:/x` still pass.

### F5b. Timeout copy
- **Owner:** `backend-dev`. **Depends on:** A1.
- **User decision 4:** the design's copy fix wins: "Claude didn't answer within **3 minutes**" (`design-system/claude.md`). The frontend already builds it from `details.timeout_s`. The backend's fallback `message` gets the same words, so there is one string.
- **Files:** `backend/tala/summary.py` and the tests that assert "within 3 min" (`test_summary_probes.py`, `test_events_jobs.py`).
- **Done when:** grep finds no "within 3 min." in `backend/`.
- **Lead task (in `.claude/`, outside architect's write area):** update the example in `.claude/skills/tala-ui-copy/SKILL.md` line 93 to "3 minutes".

### A1. Contract v1.2 and architecture doc
- **Status:** done 2026-12-01. Contract v1.2 (change-log line added) and `docs/architecture.md` §1.1, §1.2 and decisions 22–32. User decisions 1, 2 and 4 are in both. Also reworded §5: one shared SSE stream, read by Tala's own parser.
- **Owner:** `architect`. **Depends on:** none. **May start now.** None of these changes breaks either side, so the user doesn't need to approve them (§8.3). Tell `frontend-dev` and `backend-dev` when it's done.
- **`docs/api-contract.md`:**
  - §6 "Meeting · More menu" and "Meeting · Audio": Open folder is an Electron IPC call **by meeting id**. Main reads `folder_path` itself; the renderer never passes a path.
  - §3 `MeetingError` example and the `CLAUDE_TIMEOUT` text: "within 3 minutes".
  - §3 `Settings.output_folder`: must be a drive-letter path. UNC and device paths give `VALIDATION_ERROR` (F5a).
  - §1: `TALA_ALLOWED_ORIGIN` is `app://tala`, or the dev server's origin under `npm run dev`.
  - §7.2: **decision: reword, don't generate.** The types are hand-written in `frontend/src/api/*-types.ts`, mirror §3, and are covered by tests. Generating `schema.ts` now would rewrite every import with no gain for the user. Drift is caught by `tala-contract-check` against `docs/openapi.json` and by the settings client copying known fields only.
  - §7.3: MSW was never used. Reword it to "in-memory fakes, built only with `VITE_TALA_SCENARIOS=1`".
- **`docs/architecture.md`:** the Electron main process (spawn, gate, quit order), `app://tala`, the IPC list from F3, the single SSE stream, the scenario gate, and the e2e fake backend. Add each decision with its reason.
- **Done when:** the contract says v1.2 with a change-log line, and both developers have been messaged with the exact changes.

---

## Gates (after each feature: F1, F2, F3, F4, F5)

- **Q (qa-tester):**
  - Runs every suite the feature touches, plus the placeholder e2e suite.
  - Checks the feature's "done when" items itself, using `verification-before-completion`.
  - Adds missed tests.
  - Adds manual Windows checks to `docs/testing.md` under "Phase 5". F1 already has a line there. Add: kill Electron in Task Manager and confirm `python.exe` exits; first launch after a reboot (cold start under 60 s); Defender real-time scan on; turn microphone access off in Windows and check the blocked state on the real backend; a real call with a real key through Generate summary (**exactly one real Claude call is OK for this check**, user decision 3; every automated test keeps the fake); export each format, and check the PDF is light with no app chrome while the app is dark; Open folder for a meeting made before an output-folder change.
- **R (code-reviewer):** gives "OK to commit" after `tala-contract-check` and `security-and-hardening`. For this phase it checks especially:
  - the token never appears in logs, URLs other than audio, or IPC replies;
  - no path crosses IPC from the renderer;
  - the dev switches do nothing when packaged;
  - the CSP is no wider than `127.0.0.1:*`;
  - nothing calls Claude except the summary buttons.
- **Commit (lead):** one commit per concern, files staged by name, no Claude attribution.
- **D (docs-writer):**
  - **First pass (after F1) creates `docs/user-guide.md`.** It covers: install and first run, consent, recording, Generate summary, export, Open folder, Settings (API key from `ANTHROPIC_API_KEY`), and what stays on the PC.
  - Every pass updates `README.md` (how to run the app with the backend, how to run both e2e suites) and adds a Phase 5 entry to `CHANGELOG.md`.
  - Wording follows `tala-ui-copy`: "summary", never "minutes".

## Risks this plan carries

| Risk | Where it's handled |
|---|---|
| Orphaned `python.exe` (the venv launcher has a child, Electron is killed) | F1: stdin end-of-file plus a tree kill; Q manual Task Manager check |
| First launch over 60 s (cold disk, Defender scanning the venv or bundle, start-up recovery) | F1 gate with Retry; Phase 6 one-folder build; Q check after a reboot |
| Antivirus quarantines or slows the unsigned backend exe | Phase 6 (signing question); Q check with Defender on |
| CSP blocks SSE or audio (port known only at run time) | F2 `connect-src` / `media-src http://127.0.0.1:*`; the e2e test catches a block |
| Too many open connections (one stream per screen) | F2: one shared SSE stream |
| Dev server origin refused by CORS | F1 sets the origin to the dev server under `npm run dev` |
| Fakes or scenarios ship in the installer | F2 build gate plus `build:check`; R check |
| The e2e test writes to the real Documents or calls the real Claude | F4a refuses a non-temp data dir, seeds the output folder, patches Claude, guards sockets; F4b checks the real folder |
| UNC output folder leaks an NTLM hash | F5a regex before any filesystem call; F3 open-folder check |
| Token exposed to a compromised renderer | CSP, summary Markdown rendered with raw HTML off (Phase 4), no path IPC; accepted: the renderer needs the token to work |
| Audio files locked during Delete | F2 `release()` empties `src`; backend returns `FILE_IN_USE` and removes nothing |
| Sleep or hibernate drops the SSE stream | F2 reconnect plus refetch |
