# Tala

## What Tala is

Tala is a Windows meeting recorder. It records your microphone and your computer's audio (Teams, Zoom, Meet) as two separate tracks. It turns the recording into a transcript on this PC, using Whisper. When you press **Generate summary**, it sends the transcript text to Claude and writes a summary with an overview, decisions, action items, open questions and timed notes.

- **Audio stays on this PC.** Recordings and transcripts are saved in your Documents folder.
- **Only the transcript text goes to Claude.** That happens only after you press **Generate summary**.
- **Everyone must be told before recording.** Tala won't start until you tick the consent box.

There is no meeting bot. Tala is one person's tool on one Windows PC.

For step-by-step instructions for everyday use, read the [user guide](docs/user-guide.md).

## Install

Tala installs for your Windows account only. It doesn't ask for an administrator password.

**You need:** Windows 10 or Windows 11, 64-bit. The installer is CPU-only for now, so Tala transcribes on your processor and doesn't use a graphics card yet.

1. Go to the [Tala releases page](https://github.com/Lolillya/tala-meeting-summarizer/releases) and download **Tala Setup 0.1.0.exe** from the newest release (about 204 MB).
2. Close Tala if it is open, then open the file you downloaded. The installer runs without questions.
3. If Windows shows **Windows protected your PC**, press **More info**, then press **Run anyway**. Version 0.1.0 is not signed with a paid certificate, so Windows shows this warning.
4. Tala opens when the install finishes. It takes about 650 MB once installed, and it adds a **Tala** shortcut to the Start menu.
5. The first time you open Tala, it downloads the Whisper speech model (about 0.5 GB for the default **small** model). This needs an internet connection once. After that, transcription works offline.
6. To write summaries, add a Claude API key in the `ANTHROPIC_API_KEY` environment variable. The [user guide](docs/user-guide.md#before-you-start) explains how.

**Cost:** Claude API usage is billed separately by Anthropic. A Claude Pro or Max subscription doesn't cover it. A summary costs a few cents.

**Updates:** Tala doesn't update itself. Download the new **Tala Setup** file from the releases page and run it. Close Tala first.

**Uninstall:** in **Settings**, go to **Apps**, choose **Tala**, then **Uninstall**. Uninstalling never deletes your meetings or settings: `Documents\Meeting Notes` (or your chosen folder), `%LOCALAPPDATA%\Tala` and `%APPDATA%\Tala` all stay. The [user guide](docs/user-guide.md#uninstall-tala) explains how to remove them by hand.

**License:** Tala is MIT licensed. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), which also ship next to `Tala.exe`. Each release also attaches the source archives for the GPL and LGPL components it bundles.

## Status

| Phase | Work | Status |
|---|---|---|
| 1 | Design system (pen.dev tokens and components) | Done |
| 2 | 25 screen designs, light and dark | Done |
| 3 | Backend: recording, transcription, summary, meetings API | Done |
| 4 | Frontend: React screens | Done |
| 5 | Integration: Electron starts and stops the backend, and the screens use it | Done. The real backend runs the whole flow, with export (Markdown, Word, PDF, text), **Open folder**, the folder picker and notifications. The remaining manual checks move to the Phase 6 QA. See [CHANGELOG.md](CHANGELOG.md). |
| 6 | Packaging: one Windows installer | In progress. The installer builds and installs for one user with no admin prompt. A GitHub Actions workflow builds it in the cloud. The install docs are written. Still to do: QA on the installed app and the v0.1.0 release. See [the Phase 6 plan](docs/plans/phase-6-packaging.md). |

## Repo layout

- `.claude/`: project guide for Claude Code, and the agents and skills that work on Tala.
- `.github/workflows/`: the release workflow that builds the installer.
- `design-system/`: design tokens, colour rules and the pen.dev design file.
- `docs/designs/`: PNG exports of all screens, light and dark, with an index.
- `backend/`: the local Python service (FastAPI) that records, transcribes and summarizes. `tala-backend.spec` and `scripts/build-backend.ps1` package it with PyInstaller.
- `frontend/`: the Electron and React app. See `frontend/README.md`.
- `e2e/`: end-to-end browser tests for the frontend.
- `prototype/`: the first working single-file version, kept for reference.
- `docs/`: user guide, API contract, architecture, packaging notes, testing notes and the phase plans.

## Set up for development (Windows)

Tala has two parts: the Electron window in `frontend/`, and the backend in `backend/`. In development, `npm run dev` starts the backend for you, so you need the backend's virtual environment first.

### 1. Install Python 3.14

> **Use python.org Python. Never use Microsoft Store Python.** Install Python 3.14 from python.org (3.12 and 3.13 also work). The build script refuses Store Python.
>
> Why: Store Python gets its own microphone switch in Windows, so Tala can't find your mic. Store Python also redirects Tala's data to `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.x_...\LocalCache\Local\Tala`, instead of `%LOCALAPPDATA%\Tala`.
>
> Check the Python you have with `py -0p`. None of the lines may show `WindowsApps`. If one does, don't build `backend\.venv` with it. Install python.org Python, then follow step 2 again.

### 2. Create the virtual environment

Open PowerShell in the repo root, then go to the backend folder:

```powershell
cd backend
py -3.14 -m venv .venv
```

Use `py -3.12` or `py -3.13` if you installed one of those instead. The environment goes in `backend\.venv`.

### 3. Install Tala with the dev extras

```powershell
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

The `dev` extra adds pytest, ruff and pyright. You only need it for testing and checking code.

### 4. Set the Claude API key

Tala reads the key from the `ANTHROPIC_API_KEY` environment variable. Set it once for your Windows user account:

1. Open the Windows Start menu and search for "environment variables".
2. Choose **Edit environment variables for your account**.
3. Under **User variables**, add a new variable named `ANTHROPIC_API_KEY`. Paste your key as the value.
4. Open a new PowerShell window so it picks up the change.

Tala never stores the key. It doesn't write it to a file, a log or a response. It only reads it from the environment.

### 5. Install the frontend and run Tala

```powershell
cd ..\frontend
npm install
npm run dev
```

`npm run dev` opens the Tala window. Electron then:

- starts the backend with `backend\.venv\Scripts\python.exe -m tala --port 0`, in the `backend` folder;
- makes a new session token for that run and gives the backend the allowed origin, which is the dev server's address (not `app://tala`);
- shows **Tala is starting…** until the backend answers, and stops the backend when you quit.

If the venv is missing or in the wrong place, Tala shows **Tala isn't ready** with **Tala can't find its background service**. Go back to steps 2 and 3, then run `npm run dev` again.

### Dev-only switches

Set these in the same PowerShell window before `npm run dev`. They do nothing in an installed copy of Tala.

| Variable | Value | What it does |
|---|---|---|
| `TALA_NO_BACKEND` | `1` | Opens the window without starting the backend. A normal build then shows **Tala isn't ready** with "Tala's backend is switched off in this run." Placeholder screens appear only in the test build (`npm run build:e2e`). The frontend e2e helpers set this themselves. |
| `TALA_BACKEND_MODULE` | a module name, for example `tests.e2e_server` | Runs that Python module instead of `tala`. Used by tests. Run it from the `backend` folder. |

Example: `$env:TALA_NO_BACKEND = "1"` then `npm run dev`. Remove it with `Remove-Item Env:TALA_NO_BACKEND`.

### Running the backend by hand

To run the backend without Electron (for example, while you work on the API), set the two variables Electron normally sets, in the same PowerShell window:

| Variable | Value | Rules |
|---|---|---|
| `TALA_SESSION_TOKEN` | A random secret, at least 32 characters | Electron makes a new one each time it starts Tala. For development, make one with the command below. |
| `TALA_ALLOWED_ORIGIN` | `app://tala` | Exactly one origin, like `app://tala`. `*`, `null` and lists are refused. |

Make a random token:

```powershell
.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```

Then set both variables, pasting your token in place of the placeholder:

```powershell
$env:TALA_SESSION_TOKEN = "paste-your-token-here"
$env:TALA_ALLOWED_ORIGIN = "app://tala"
```

These variables last only for this PowerShell window. A token that is 32 characters or longer is required. A shorter one makes the backend exit with `TALA_SESSION_TOKEN is too short`.

Run the backend:

```powershell
.venv\Scripts\python.exe -m tala --port 0
```

`--port 0` lets the system pick a free port on `127.0.0.1`. Tala prints one line when it is ready:

```text
TALA_PORT=54321
```

The number after `TALA_PORT=` is the port. Check that the backend answers at `http://127.0.0.1:<port>/api/v1/health`. This check needs no token. Press Ctrl+C to stop the backend.

If the backend exits right away, read the one-line message it prints. It names the variable or the port that needs fixing. Exit code 2 means a variable is missing or unsafe. Exit code 3 means the port is taken or Tala can't write to its data folder.

To run the API directly with uvicorn (for example, while you work on the code), keep the access log off. The access log would write the token from the query string:

```powershell
.venv\Scripts\python.exe -m uvicorn tala.api.app:create_app --factory --host 127.0.0.1 --no-access-log
```

The same two variables are still required.

### Where Tala keeps its data

| What | Where |
|---|---|
| Meeting history (database) | `%LOCALAPPDATA%\Tala\tala.db` |
| Settings | `%LOCALAPPDATA%\Tala\settings.json` |
| Whisper models | `%LOCALAPPDATA%\Tala\models\` |
| Logs | `%LOCALAPPDATA%\Tala\logs\tala.log` (up to 4 files of 1 MB each) |
| Electron's own files (browser cache) | `%APPDATA%\Tala\` |
| Meetings (audio, transcript, summary) | `Documents\Meeting Notes\` by default. You can change it in settings. |

Set `TALA_DATA_DIR` to use a different folder than `%LOCALAPPDATA%\Tala`. The logs never contain your token, the API key, query strings, transcript text or tracebacks.

The output folder must be a full drive-letter path, like `C:\Users\you\Documents`. UNC paths (`\\server\share`) and device paths (`\\?\`, `\\.\`) are refused before Tala touches them. A saved network folder falls back to the default folder.

## Tests and checks

### Backend

Run these from the `backend` folder, with the virtual environment set up.

| Command | What it does |
|---|---|
| `.venv\Scripts\python.exe -m pytest` | Runs the fast test suite (about 5 min). Skips the `slow` tests. |
| `.venv\Scripts\python.exe -m pytest -m slow` | Runs the `slow` tests, which start the real `python -m tala` process (about 2.5 min). The bundle smoke test is skipped unless `TALA_BUNDLE_EXE` is set (see [Build the installer](#build-the-installer)). |
| `.venv\Scripts\ruff.exe check .` | Lints the code. |
| `.venv\Scripts\ruff.exe format --check .` | Checks formatting without changing files. |
| `.venv\Scripts\pyright.exe --pythonpath .venv\Scripts\python.exe` | Runs the type checker. |

The tests need no microphone, no speakers, no Whisper model, no network and no API key. They use fakes for audio, Whisper and Claude.

`backend/tests/e2e_server.py` is a test-only entry point. It runs the real backend with the same fakes, and it refuses to start unless `TALA_DATA_DIR` is under the system temp folder. It is never packaged.

### Frontend and end-to-end

Run these from the `frontend` folder.

| Command | What it does |
|---|---|
| `npm test` | Runs the Vitest suite. Use `npm test` rather than `npx vitest` (see `frontend/README.md`). |
| `npm run lint` | Lints the code. |
| `npm run typecheck` | Checks the types. |
| `npm run build` | Builds the normal app (no test code). |
| `npm run build:e2e` | Builds the test-only app with the placeholder screens. Run this before Playwright. |
| `npm run build:check` | Runs the normal build, then fails if `out/` contains any placeholder or test-only code. Run it before you package Tala. |

Playwright opens the built app in `frontend/out`, so build first. Run `npm run build:e2e`, then, from `e2e`:

| Command | What it does |
|---|---|
| `npx playwright test` | Runs every suite. The placeholder suites open the app with `TALA_NO_BACKEND=1` and need no backend. |
| `npx playwright test tests/full-flow.spec.ts` | Runs the full flow on the real backend: record, stop, **Transcript ready**, then **Generate summary**. |

The full-flow test starts the backend from `backend\.venv` (set up in steps 2 and 3, with the dev extras). It uses fake audio, Whisper and Claude, so it needs no microphone, model download or API key. It checks that no transcript goes to Claude before **Generate summary** is pressed. Its files go to a temp folder, and it never touches your Meeting Notes folder. The Playwright suite uses PowerShell and `taskkill`, so run it on Windows.

`out/` built by `npm run build:e2e` contains the test code. Run `npm run build:check` before you package Tala, so the installer gets a clean build.

## Build the installer

Build on a PC set up as in [Set up for development](#set-up-for-development-windows). `backend\.venv` must come from python.org Python 3.12 to 3.14. The build script refuses the Microsoft Store version. From the `frontend` folder:

```powershell
npm run dist
```

This does three things:

1. It runs `npm run build:check`, so no test code gets into the app.
2. It builds the backend into `backend\dist\tala-backend\` with PyInstaller (`backend\scripts\build-backend.ps1`).
3. It builds the installer with electron-builder.

The installer is `frontend\dist\Tala Setup <version>.exe`, about 204 MB. Build output is never committed.

What the installer does:

- **It installs for the current Windows user only, with no admin prompt.** The app goes in `%LOCALAPPDATA%\Programs\tala`, about 650 MB.
- **It adds a Start-menu shortcut** named Tala.
- **It is unsigned.** Windows SmartScreen may say "Windows protected your PC". Choose **More info**, then **Run anyway**.
- **It transcribes on the CPU.** The installer doesn't include the GPU libraries.
- **Uninstalling keeps your data:** `Documents\Meeting Notes`, `%LOCALAPPDATA%\Tala` and `%APPDATA%\Tala` stay.

To check the built backend before you install, close Tala, then run this from the `backend` folder:

```powershell
$env:TALA_BUNDLE_EXE = "$PWD\dist\tala-backend\tala-backend.exe"
.venv\Scripts\python.exe -m pytest -m slow tests/test_bundle_smoke.py
```

The smoke test starts the built `tala-backend.exe`, downloads the `tiny` Whisper model (it needs internet), transcribes a short spoken clip and exports a Word file. It never calls Claude.

### Release workflow

`.github/workflows/release.yml` runs on GitHub's Windows runner. It needs no secrets.

- **Run workflow** (on the Actions tab): runs every check, builds the installer, runs the smoke test, and keeps the installer as a download for 7 days.
- **Pushing a `v*` tag** (for example `v0.1.0`) does the same, then makes a **draft** GitHub release with the installer attached. The tag must match the version in `frontend/package.json` and `backend/pyproject.toml`. Publish the draft by hand.

## Privacy

- **Audio stays on this PC.** Tala records, saves and transcribes audio locally. It never uploads audio.
- **Only the transcript text goes to Claude.** Tala sends it to `https://api.anthropic.com` and nowhere else. `ANTHROPIC_BASE_URL` is ignored.
- **Claude is called only when you press Generate summary.** Tala never sends a transcript on its own. Regenerating a summary also needs a click.
- **The backend listens on 127.0.0.1 only.** Other computers and other programs on the network can't reach it. The app's Content Security Policy allows connections to 127.0.0.1 only. Each launch of Tala makes a new session token, so the backend only answers the app that started it.
- **One other network use: the Whisper model download.** The first time you use a Whisper model, Tala downloads it from Hugging Face. After that, Tala works offline.
- **Consent is required.** Tala won't start a recording until the user confirms that everyone in the meeting was told.

## Links

- [User guide](docs/user-guide.md): how to use Tala, step by step.
- [API contract](docs/api-contract.md): every endpoint, event and error code.
- [Architecture](docs/architecture.md): how the backend is built.
- [Packaging notes](docs/packaging-notes.md): what Electron and the installer must do for the backend.
- [Phase 6 plan](docs/plans/phase-6-packaging.md): the packaging tasks and where they stand.
- [Testing](docs/testing.md): the automated suites and the manual checklist for a real PC.
- [Changelog](CHANGELOG.md): what changed in each phase and each release.
- [License](LICENSE) (MIT) and [third-party notices](THIRD_PARTY_NOTICES.md): the open-source parts Tala bundles.
