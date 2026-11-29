# Tala

## What Tala is

Tala is a Windows meeting recorder. It records your microphone and your computer's audio (Teams, Zoom, Meet) as two separate tracks. It turns the recording into a transcript on this PC, using Whisper. When you press **Generate summary**, it sends the transcript text to Claude and writes a summary with an overview, decisions, action items, open questions and timed notes.

- **Audio stays on this PC.** Recordings and transcripts are saved in your Documents folder.
- **Only the transcript text goes to Claude.** That happens only after you press **Generate summary**.
- **Everyone must be told before recording.** Tala won't start until you tick the consent box.

There is no meeting bot. Tala is one person's tool on one Windows PC.

## Status

| Phase | Work | Status |
|---|---|---|
| 1 | Design system (pen.dev tokens and components) | Done |
| 2 | 25 screen designs, light and dark | Done |
| 3 | Backend: recording, transcription, summary, meetings API | Done, pending your review |
| 4 | Frontend: React screens | In progress |
| 5 | Integration: Electron starts the backend | Not started |
| 6 | Packaging: one Windows installer | Not started |

## Repo layout

- `.claude/`: project guide for Claude Code, and the agents and skills that work on Tala.
- `design-system/`: design tokens, colour rules and the pen.dev design file.
- `docs/designs/`: PNG exports of all screens, light and dark, with an index.
- `backend/`: the local Python service (FastAPI) that records, transcribes and summarizes.
- `frontend/`: the Electron and React app. See `frontend/README.md`.
- `e2e/`: end-to-end browser tests for the frontend.
- `prototype/`: the first working single-file version, kept for reference.
- `docs/`: API contract, architecture, packaging notes, testing notes and the phase plans.

## Backend: set up and run

The backend runs on `127.0.0.1` only. You don't need it to use Tala's screens, but you need it to record, transcribe and summarize. The steps below are for a Windows PC.

### 1. Install Python 3.12 or 3.13

Install Python 3.12 or 3.13 from python.org. Tala doesn't support 3.14 yet (see `backend/pyproject.toml`).

### 2. Create the virtual environment

Open PowerShell in the repo root, then go to the backend folder:

```powershell
cd backend
py -3.12 -m venv .venv
```

Use `py -3.13` if you installed 3.13. The environment goes in `backend\.venv`.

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

### 5. Set the session token and allowed origin

The backend refuses to start without these two variables. Set them in the same PowerShell window you use to run the backend.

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

### 6. Run the backend

```powershell
.venv\Scripts\python.exe -m tala --port 0
```

`--port 0` lets the system pick a free port on `127.0.0.1`. Tala prints one line when it is ready:

```text
TALA_PORT=54321
```

The number after `TALA_PORT=` is the port. Check that the backend answers at `http://127.0.0.1:<port>/api/v1/health`. This check needs no token. Press Ctrl+C to stop the backend.

If the backend exits right away, read the one-line message it prints. It names the variable or the port that needs fixing. Exit code 2 means a variable is missing or unsafe. Exit code 3 means the port is taken or Tala can't write to its data folder.

#### Development without Electron

To run the API directly with uvicorn (for example, while you work on the code), keep the access log off. The access log would write the token from the query string:

```powershell
.venv\Scripts\python.exe -m uvicorn tala.api.app:create_app --factory --host 127.0.0.1 --no-access-log
```

The same two variables are still required.

### 7. Where Tala keeps its data

| What | Where |
|---|---|
| Meeting history (database) | `%LOCALAPPDATA%\Tala\tala.db` |
| Settings | `%LOCALAPPDATA%\Tala\settings.json` |
| Whisper models | `%LOCALAPPDATA%\Tala\models\` |
| Logs | `%LOCALAPPDATA%\Tala\logs\tala.log` (up to 4 files of 1 MB each) |
| Meetings (audio, transcript, summary) | `Documents\Meeting Notes\` by default. You can change it in settings. |

Set `TALA_DATA_DIR` to use a different folder than `%LOCALAPPDATA%\Tala`. The logs never contain your token, the API key, query strings, transcript text or tracebacks.

### 8. Run the tests

Run these from the `backend` folder, with the virtual environment set up.

| Command | What it does |
|---|---|
| `.venv\Scripts\python.exe -m pytest` | Runs the fast test suite (about 5 min). Skips the `slow` tests. |
| `.venv\Scripts\python.exe -m pytest -m slow` | Runs the `slow` tests, which start the real `python -m tala` process (about 2.5 min). |
| `.venv\Scripts\ruff.exe check .` | Lints the code. |
| `.venv\Scripts\ruff.exe format --check .` | Checks formatting without changing files. |
| `.venv\Scripts\pyright.exe --pythonpath .venv\Scripts\python.exe` | Runs the type checker. |

The tests need no microphone, no speakers, no Whisper model, no network and no API key. They use fakes for audio, Whisper and Claude.

## Privacy

- **Audio stays on this PC.** Tala records, saves and transcribes audio locally. It never uploads audio.
- **Only the transcript text goes to Claude.** Tala sends it to `https://api.anthropic.com` and nowhere else. `ANTHROPIC_BASE_URL` is ignored.
- **Claude is called only when you press Generate summary.** Tala never sends a transcript on its own. Regenerating a summary also needs a click.
- **The backend listens on 127.0.0.1 only.** Other computers and other programs on the network can't reach it.
- **One other network use: the Whisper model download.** The first time you use a Whisper model, Tala downloads it from Hugging Face. After that, Tala works offline.
- **Consent is required.** Tala won't start a recording until the user confirms that everyone in the meeting was told.

## Frontend

The Electron and React app is in `frontend/`. See `frontend/README.md` for its setup.

## Links

- [API contract](docs/api-contract.md): every endpoint, event and error code.
- [Architecture](docs/architecture.md): how the backend is built.
- [Packaging notes](docs/packaging-notes.md): what Electron and the installer must do for the backend.
- [Testing](docs/testing.md): the automated suites and the manual checklist for a real PC.
- [Changelog](CHANGELOG.md): what changed in each phase.
