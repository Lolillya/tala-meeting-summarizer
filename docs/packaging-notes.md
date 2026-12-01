# Packaging notes for Phase 5 (Electron) and Phase 6 (installer)

Short list of what Electron and the installer must do for the backend. Contract: `docs/api-contract.md` v1.1.

Phase 6 tasks and decisions (CPU-only, unsigned, NSIS per-user, data kept on uninstall): `docs/plans/phase-6-packaging.md`.

## Phase 5: Electron starts and stops the backend

**Start** (`python -m tala --port 0`, or the PyInstaller exe with the same arguments):

- Environment: `TALA_SESSION_TOKEN` (32+ random characters, new every launch), `TALA_ALLOWED_ORIGIN` (exactly one origin, `app://tala`). `ANTHROPIC_API_KEY` is passed through from the user's environment, never stored. `TALA_DATA_DIR` is optional (default `%LOCALAPPDATA%\Tala`).
- Without a valid token or origin the backend prints one line to stderr (`Tala can't start: ...`) and exits with code 2. A port that is taken exits with code 3.
- There is no `--host`: the backend always binds `127.0.0.1`.
- Port: use `--port 0`. The backend binds first, then prints one line on stdout, `TALA_PORT=<n>`, before it serves. Read stdout until that line. Electron must not pick a port itself (races).
- **stdin must be a pipe** (`stdio: ['pipe', 'pipe', 'pipe']`). The backend shuts down when stdin reaches end of file, which is how it notices Electron died. `'ignore'` or `/dev/null` closes stdin at once and the backend exits straight away.
- **Keep reading both pipes.** Electron must keep reading the child's stdout and stderr until it exits (or use `'ignore'` for stderr). If a pipe fills up, the backend blocks inside its logging and stops answering.
- **Console build only.** A PyInstaller `--noconsole` build may have `sys.stdin` and `sys.stdout` set to `None`: `print` would crash and the stdin watcher would never run. Use a console build and start it with `windowsHide: true`. The backend exits 3 with one line on stderr if stdout is missing, and logs a warning if stdin is missing (it then can't notice Electron closing). Phase 6 must confirm this on the real installer build.
- Poll `GET /api/v1/health` (no token) until it answers `200`. Budget: **at least 60 s** on first launch (cold start, antivirus scan of the bundle, start-up recovery). Show Tala's "starting" state meanwhile; fail with a plain message after the budget.
- Hold `app.requestSingleInstanceLock()`. A second Electron must quit (or focus the first window), so a second backend never runs start-up recovery over a live one.
- Load the renderer from a custom protocol, `app://tala` (registered as privileged and standard), not `file://`. A `file://` page sends `Origin: null`, which the backend refuses on purpose.

**Stop** on quit:

1. Ask the user first if a recording is running (the backend would save it, but the user should know).
2. `POST /api/v1/shutdown` with the Bearer token. It answers `202 {"stopping_recording": bool}`.
3. Wait up to **30 s** for the process to exit (saving a long recording converts two WAVs). Then kill it. A killed backend is safe: start-up recovery repairs the files at the next launch.
4. Closing the child's stdin does the same as `/shutdown`.

Order inside the backend: stop the sound check, stop the recording (files closed, `transcribe` job queued), close the event hub (ends `/events` streams, which uvicorn would otherwise wait for), stop the job workers, tell uvicorn to exit. All of it shares one budget: **22 s** for the steps before uvicorn (the recording gets up to 20 s, the workers whatever is left, at most 5 s), plus at most **3 s** for uvicorn's own graceful wait, so the process exits within about 25 s, inside Electron's 30 s. A second shutdown pass (the server's own stop) is skipped when this one already ran.

**Logs:** `%LOCALAPPDATA%\Tala\logs\tala.log` (rotating, 1 MB x 4, UTF-8), and stderr. No tokens, query strings, transcript text or tracebacks. Electron may capture stderr for its own log.

## Phase 6: Windows notifications

- Call `app.setAppUserModelId(<electron-builder appId>)` early in startup, matching the Start-menu shortcut. Without it, toasts show as "electron.app.Electron" and clicking one may not open Tala. Check by hand after installing: a summary finishing while Tala is in the background shows a Tala toast, and clicking it opens that meeting.

## Phase 6: PyInstaller (built in P1: `backend/tala-backend.spec`, `backend/scripts/build-backend.ps1`)

- **Python 3.14** (python.org, never Microsoft Store Python). `requires-python` is `>=3.12,<3.15`: onnxruntime has no 3.15 wheel yet. 3.13 gets no more bug fixes or installers. The P1 bundle was built on 3.14.10 and is 292 MB before compression.

Hidden data and binaries the bundle must include, or transcription fails at run time:

- `faster_whisper/assets/silero_vad_v6.onnx`: transcription uses `vad_filter=True`. `collect_data_files("faster_whisper")` does it.
- `onnxruntime` (its DLLs and providers): `collect_all("onnxruntime")`.
- `ctranslate2` native DLLs: `collect_all("ctranslate2")`.
- `av` (PyAV) and its bundled FFmpeg DLLs: `collect_all("av")`.
- `pyaudiowpatch` (the `_portaudiowpatch` extension).
- uvicorn picks its loop, protocol and lifespan classes by name, so PyInstaller misses them: add `uvicorn.logging`, `uvicorn.loops.auto`, `uvicorn.protocols.http.auto`, `uvicorn.lifespan.on` as hidden imports.
- `hf_xet` dist-info: `copy_metadata("hf_xet")`. huggingface_hub decides whether to use xet by finding that dist-info, so without it the frozen app would fall back to plain HTTP downloads and behave differently from dev.
- **No certifi needed at run time.** anthropic and huggingface_hub go through httpx2 → httpcore2 → `truststore`, which checks TLS against the Windows certificate store. So corporate TLS-inspection proxies (their root certificate is in the Windows store) work, and `cacert.pem` is correctly absent from `_internal/`. Don't add certifi's CA bundle: a bundled CA file would ignore those company certificates.
- **CUDA: decided (D1, 2026-12-01): CPU-only installer.** The cuBLAS and cuDNN DLLs (hundreds of MB, NVIDIA only) are not bundled, and the CUDA warm-up falls back to CPU. An optional GPU download is post-MVP.
- The Whisper model is never bundled: it downloads once into `%LOCALAPPDATA%\Tala\models` (`transcription.models_dir()`). `tala/__init__.py` sets `HF_HOME` to `%LOCALAPPDATA%\Tala\hf` for anything else Hugging Face caches, and turns off Hugging Face telemetry and the ambient token (`HF_HUB_DISABLE_TELEMETRY`, `HF_HUB_DISABLE_IMPLICIT_TOKEN`, `HF_XET_TELEMETRY_ENABLED`). A value the user set wins.
- Use a one-folder build, not one-file: one-file unpacks to a temp folder on every start and blows the 60 s poll budget.
- The package version in the bundle metadata feeds `/health`: include `tala` dist-info (`copy_metadata("tala")`).

## Phase 5 F1: where Electron looks for the backend

- Unpackaged: `backend/.venv/Scripts/python.exe -m tala --port 0`, cwd `backend/`.
- Packaged: `process.resourcesPath/backend/tala-backend.exe --port 0`, cwd `process.resourcesPath/backend`. Phase 6 must put the one-folder build there (electron-builder `extraResources`).
