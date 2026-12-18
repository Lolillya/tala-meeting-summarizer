# Phase 6 plan: packaging

> **Goal:** one Windows installer, `Tala Setup 0.1.0.exe`. It installs Tala for the current user with no admin prompt and starts the bundled backend with no console window. On a clean PC it records, transcribes on the CPU and writes a summary after **Generate summary**. Uninstalling never touches the user's meetings. A `v*` tag builds, tests and attaches the installer to a **draft** GitHub Release, and the user publishes it.
> **Author:** `architect`, 2026-12-01. **Inputs:** `.claude/CLAUDE.md`, `docs/packaging-notes.md`, `docs/plans/phase-5-integration.md`, `docs/architecture.md`, `frontend/package.json`, `frontend/src/main/backend-logic.ts` (`spawnPlan`), `backend/pyproject.toml`, `.claude/learnings.md` ("Microsoft Store Python breaks the mic", "PyAV 19 breaks faster-whisper 1.2"), `docs/testing.md` (Phase 6 lines).

## Where we stopped (2026-12-02): P3 done, P4 next

- **P1 done** (commits `5796f8a`, `6a3dd48`, `863ab5e`; reviewed, OK to commit).
  - Built on python.org **Python 3.14.10** (the user moved from 3.13: no more bug fixes or installers for 3.13; onnxruntime has no 3.15 wheel yet, so `requires-python` is `>=3.12,<3.15`).
  - `backend\dist\tala-backend\` is **292 MB** before compression.
  - On this PC: fast pytest 1944 passed; slow 13 passed + 1 xfailed; bundle smoke test 3 passed (start, `/health` version, recovery, `/devices` loads PyAudioWPatch, `tiny` model download through xet, TTS speech transcribed, Word export, shutdown, stdin EOF, no-token exit 2).
  - The user's `backend\.venv` is now on 3.14.10. The old Store Python venv is kept as `backend\.venv-store-old` until the user deletes it.
  - Build warnings, both harmless (reviewed): optional `onnx` module missing (only `onnxruntime.tools` uses it), `tzdata` not found (Tala uses no `ZoneInfo`).
  - `hf_xet` dist-info is bundled (`copy_metadata`), so the frozen app downloads the same way as dev.
- **Notes for later tasks (from the P1 review):**
  - P3: `pip install -e` has no lock or constraints file, so CI can pick newer versions inside the ranges than the ones tested here. Consider pinning the tested versions for the release build.
  - P3: the build writes PyInstaller's cache to `%LOCALAPPDATA%\pyinstaller` and pip's to `%LOCALAPPDATA%\pip\cache`. Fine for CI; set `PYINSTALLER_CONFIG_DIR` if that matters locally.
  - P3: check that the `windows-latest` runner has a text-to-speech voice (the smoke test needs one).
  - ~~P-b in this plan says the bundle needs certifi.~~ Corrected by A1: anthropic and huggingface_hub use httpx2 → httpcore2 → `truststore` and the Windows certificate store (so corporate TLS-inspection proxies work). `cacert.pem` is correctly absent.
- **A1 done** (architect, 2026-12-01): `docs/architecture.md` has the Packaging component, the installed layout, decisions 33–48 (D1–D7, P-a to P-i) plus 49 (Python 3.14) and 50 (truststore, `hf_xet`), and the Phase 6 risks. `docs/packaging-notes.md` closes the CUDA question (D1) and records truststore, `hf_xet` and Python 3.14. No contract change; the lead tells `frontend-dev` and `backend-dev` when they next start (no teammates were running to message).
- **P2a done** (`59df3f0`, `a40c26d`): icon PNGs at 16, 24, 32, 48, 256 px in `frontend/resources/`; the App icon component gained 24 and 48 px.
- **P2b built and installed** (`d7f7db9`, `0d66dfe`, reviewed). Installer `Tala Setup 0.1.0.exe` is **204 MB**; installed size **652 MB**; app.asar 2.2 MB (no `node_modules`). Silent per-user install on the user's PC: no admin prompt, folder `%LOCALAPPDATA%\Programs\tala` (lowercase: from the package `name`), Start-menu shortcut `Tala`, publisher Lolillya. Installed Tala reached `/health` 200 in about 1 s; processes are `Tala.exe` + `tala-backend.exe`, no `python.exe`.
- **P2b uninstall and reinstall checked (2026-12-02).** The user uninstalled and reinstalled; Tala works normally. Afterwards `%LOCALAPPDATA%\Tala` (with `tala.db` and `logs`), `%APPDATA%\Tala` and both meetings in `Documents\Meeting Notes` were still there. Still to confirm in P4: no console flash, the Start-menu icon, and quit leaving no `tala-backend.exe`.
- **P3 done (2026-12-02): the first manual run of `.github/workflows/release.yml` on `main` is green.**
  - Build job on `windows-latest`, in this order: the versions agree; backend checks (`pip install -c constraints.txt`, ruff, pyright, pytest); frontend checks; `npm run dist`; the notices are regenerated and must match the committed file; the bundle smoke test (the runner has a TTS voice); no tracked changes; the installer is uploaded as artifact `tala-installer` (7 days).
  - Release job: only on a `v*` tag push. It downloads the GPL/LGPL source archives in `backend/scripts/gpl-sources.txt`, checks each sha256, and creates a draft release with the installer and the archives.
  - The P1 review's pinning note is closed: `backend/constraints.txt` pins the tested versions, and CI uses Python 3.14.10.
  - Fixed on the first run (`2519dd9`): `.gitattributes` keeps `THIRD_PARTY_NOTICES.md` as LF, so a CRLF checkout doesn't make the "no tracked changes" check fail.
- **License and notices (user decisions, 2026-12-02):** MIT (`LICENSE`). `THIRD_PARTY_NOTICES.md` is generated by `backend/scripts/third_party_notices.py`, and it fails if the bundle ships an unlisted package or the PyAV version changes. The installer puts `LICENSE.txt` and `THIRD_PARTY_NOTICES.md` next to `Tala.exe`. GPL/LGPL source archives go on every release (option 1).
  - Open for a licensing review, not blocking: exact-version source archives for the BSD codecs (only links now), and the relinking question for the libiconv inside lxml.
- **P4 mostly done (2026-12-18):** QA plus the user's real-PC checks pass (see `docs/testing.md`, "Phase 6: installed build"). Still open: 1 (fresh profile and SmartScreen), 12 (non-ASCII user name), the window glance in 8, the installer close prompt in 10, and the unidentified 20 x 20 px button in 11.
- **P5 docs done (2026-12-18):** README install section, user-guide install, uninstall and file locations, CHANGELOG 0.1.0 (`3a87c5c`, `9f9be0d`, `82d23da`).
- **History and email check done (2026-12-18):** all 187 commits on `origin/main` scanned. No real secrets (every `sk-ant-` string is a test fake), no `.env`, audio, database or key files, no work identifiers, no Claude trailers. Every commit uses the user's personal Gmail; **user decision: keep it**, no history rewrite. `design-system.pen` is encrypted and was not scanned.
- **Released (2026-12-18):** the repo is public; tag `v0.1.0` on `2b8bdb1`; the release run was green; the user published the draft at 06:52 UTC with `Tala.Setup.0.1.0.exe` (GitHub turns the spaces into dots) and the 6 GPL/LGPL source archives. **Phase 6 complete.**
- **Phase 5:** complete (the user moved on). Its manual checks are still open; see "Open from Phase 5".

## User decisions (2026-12-01, all as recommended)

| # | Decision |
|---|---|
| D1 | **CPU-only installer.** CUDA DLLs (cuBLAS, cuDNN) aren't bundled. The CUDA warm-up already falls back to CPU. An optional GPU download is post-MVP. |
| D2 | **Unsigned for v0.1.0.** No paid certificate. The user guide explains SmartScreen's "More info → Run anyway". |
| D3 | **NSIS, per-user, no admin prompt.** Installs under `%LOCALAPPDATA%\Programs\`, with a Start-menu shortcut. |
| D4 | **Uninstall never deletes user data:** `Documents\Meeting Notes` (or the chosen output folder), `%LOCALAPPDATA%\Tala` (db, settings, models, logs), and Electron's `%APPDATA%\Tala` (first-run flag, theme). |
| D5 | **No auto-update.** No update server, no `electron-updater`, no `latest.yml` feed. New versions come from GitHub Releases. |
| D6 | **MIT license** for Tala (`LICENSE` at the root). The copied skills keep their own MIT and Apache-2.0 files. |
| D7 | **GitHub Actions:** a `v*` tag builds on `windows-latest`, runs the tests, and attaches the installer to a **draft** release. The user publishes it. Build output is never committed. |
| — | App ID `io.github.lolillya.tala`, product name **Tala**, version **0.1.0**. One repo: `main` stays releasable, and features go on short branches. |

## Architect decisions for this phase (and why)

| # | Decision | Why |
|---|---|---|
| P-a | **Installer resources live in `frontend/resources/`**, set with electron-builder `directories.buildResources: resources`, not the default `build/`. | The root `.gitignore` ignores `build/` everywhere, so an icon in `frontend/build/` would never be committed. |
| P-b | **Bundle smoke test through the real API only.** The shipped exe gets no test-only flag. The test seeds a "crashed" meeting with the dev venv's own `tala.storage`, then lets the bundle's start-up recovery and **Try again** (`POST /meetings/{id}/transcribe`) transcribe it. | Missing DLLs and data files show up only at run time. This path runs recovery, 16 kHz conversion, PyAV decode, VAD onnx, ctranslate2 and the model download (TLS through httpx2 and `truststore`, which uses the Windows certificate store; no certifi) inside the frozen exe, and it adds nothing to the product. |
| P-c | **Speech for the smoke test comes from Windows' own text-to-speech** (`System.Speech` in PowerShell), made at test time. | `*.wav` is gitignored, and a sine tone gives VAD nothing to keep. SAPI is built into Windows and is free, so the test can check that a known word appears in `transcript.txt`. |
| P-d | **One version everywhere.** The workflow fails unless the tag `vX.Y.Z` equals `frontend/package.json` `version` and `backend/pyproject.toml` `version`. `/health` reports the bundle's version. | Three places hold the version, and a mismatch would ship a wrong `/health` or installer name with no error. |
| P-e | **From v0.1.0 on, the stored formats are released.** That covers SQLite schema V1, `settings.json` fields and the meeting-folder layout. `storage.py` says V1 "is still edited in place"; after the tag, every schema change is a new numbered migration. | Users who install 0.1.0 keep their `tala.db` across reinstalls (D4). Editing V1 in place after that would break their history. |
| P-f | **No UPX.** The PyInstaller build uses a console exe, one-folder, `upx=False`, and excludes `tkinter`. | UPX-packed DLLs raise antivirus false positives and can break native DLLs. One-folder avoids unpacking to temp on every start (60 s budget). The console exe keeps stdin and stdout (packaging notes). |
| P-g | **Electron fuses off:** `RunAsNode`, `EnableNodeOptionsEnvironmentVariable` and `EnableNodeCliInspectArguments` are turned off, and `OnlyLoadAppFromAsar` is turned on, through electron-builder's `electronFuses`. | Built into electron-builder and free. An installed Tala.exe then can't be reused as a general Node runtime or debugged into from outside to read the session token. |
| P-h | **Two new build-only dependencies, approved here:** `pyinstaller` (backend `build` extra) and `electron-builder` (frontend devDependency). Nothing else. | Both are free and open source. PyInstaller is GPL-2.0 with a **bootloader exception**: the exception lets Tala ship the built exe under MIT. PyInstaller itself isn't linked into Tala's code. electron-builder is MIT. |
| P-i | **Release upload with the preinstalled `gh` CLI and the built-in `GITHUB_TOKEN`.** electron-builder runs with `--publish never`. The workflow uses only GitHub's own actions (`checkout`, `setup-python`, `setup-node`). | No secrets to set up, no third-party action that could change under us, and no update feed (D5). |

## Definition of done for Phase 6

1. `npm run dist` (in `frontend/`, on python.org Python) builds `frontend/dist/Tala Setup 0.1.0.exe`. Its size is recorded in this plan and in the README.
2. The bundle smoke test (P1) passes on the built `tala-backend.exe`, both locally and in CI.
3. `.github/workflows/release.yml` passes on a manual run (`workflow_dispatch`, installer kept as a workflow artifact). After the user says go, the `v0.1.0` tag run creates a **draft** release with the installer attached.
4. The P4 checklist passes on the installed build. That includes the user's own check on their PC from a fresh Windows profile, with one real Claude call.
5. `README.md` (Install), `docs/user-guide.md` (install, SmartScreen, uninstall), `CHANGELOG.md` 0.1.0, `LICENSE` and `THIRD_PARTY_NOTICES.md` are current. The user has reviewed the phase and published the draft release.

## Order

```
 P1 backend bundle + smoke test (backend-dev)         P2a icon export from pen.dev (ui-designer)    ┐
  │                                                   P2b electron-builder config (frontend-dev)    │ may start now
  │                                                   A1 architecture.md + packaging notes (architect) ┘
  ▼
 P2b npm run dist end to end (frontend-dev; needs P1, P2a)
  ▼
 P3 release workflow (backend-dev; needs P1, P2b)
  ▼
 P4 QA on the installed build (qa-tester, then the user's real-PC check; needs P3's first green run)
  ▼
 P5 docs (docs-writer; drafting may start after P2b) ──▶ user says go ──▶ lead tags v0.1.0 ──▶ CI draft release ──▶ user publishes

 Every task then goes: Q (qa-tester) ──▶ R (code-reviewer "OK to commit") ──▶ lead commits, split by concern ──▶ D (docs-writer)
```

## Ground rules for every task

- **Owners edit only their own folders**, as in Phase 5. `backend-dev` also owns `.github/workflows/` for P3. `ui-designer` is the only one who opens pen.dev.
- **No dependency beyond P-h.** If a task needs another package or tool (an `.ico` builder, an action from the Marketplace), ask `architect` first.
- **No paid service.** No code-signing certificate, no paid runners, no update server. If something turns out to need one, stop and tell the lead.
- **Never commit build output:** `backend/build/`, `backend/dist/`, `frontend/dist/`, `frontend/out/`, `*.exe`, `*.blockmap`. The existing `.gitignore` files already cover `dist/`, `build/` and `out/`. P1 and P2b check `git status` stays clean after a full build.
- **The packaged app keeps every Phase 5 guarantee:** dev switches off, no scenarios (`build:check`), `127.0.0.1` only, token never logged, summary only on request.

---

## Open from Phase 5 (not Phase 6 work, tracked here so it isn't lost)

1. **User's Phase 5 manual checks** in `docs/testing.md`, with one real Claude call. Includes **retrying "Test meeting 2"** (it failed at 0% with the PyAV 19 `metadata_errors` error) after the `av>=18,<19` pin: Try again on that meeting should now reach Transcript ready.
2. **Optional dev-only bug:** `mic_blocked_by_windows()` reads only the global and `NonPackaged` ConsentStore keys. It misses Store Python's per-package `Deny`, so a dev venv on Store Python shows "can't find a microphone" instead of the blocked screen. The installed PyInstaller exe isn't a packaged app, so users never see this. Fix only if cheap (read the matching package subkey). Otherwise, the dev-setup warning in P5 covers it.
3. **Mapped-drive output folder:** decided 2026-12-01: **allow it** (no code change). The user guide (P5) notes that a recording saved to a network drive can fail if the connection drops.

**User answers to the plan's questions (2026-12-01):**
- **Python:** the user installs python.org Python **3.14** themselves (changed from 3.13 on 2026-12-01: 3.13 gets no more bug fixes or installers; every binary dependency has 3.14 wheels). Then the lead rebuilds `backend\.venv` on it.
- **Repo:** stays private while building. It goes **public before the v0.1.0 release is published**, after checking the commit email and history. The README install steps assume a public repo.
- **Defender false positive:** only if it actually happens, ask the user at that time. The user submits the file to Microsoft's form themselves.
4. **Five Atlassian connector design questions:** post-MVP, don't build before Phase 6 is done (CLAUDE.md "After the MVP").

---

## P1. Backend bundle and smoke test

- **Owner:** `backend-dev`. **Depends on:** none. **May start now.**
- **Files:**
  - `backend/tala-backend.spec` (new).
  - `backend/scripts/build-backend.ps1` (new).
  - `backend/pyproject.toml` (a `build` extra with `pyinstaller`, pinned to its current major version).
  - `backend/tests/test_bundle_smoke.py` (new).
  - A small entry script only if `tala/__main__.py` can't be the PyInstaller script as is (it must use absolute imports).
- **Reuses:** `tala.__main__.main()`, `tala.storage` (to seed), `transcription.models_dir()`, the `slow` subprocess helpers in `backend/tests/`, and the Phase 3 `tala-test-mocks` patterns for the parts that stay faked.
- **Does:**
  - **Spec** (everything from `docs/packaging-notes.md`):
    - one-folder build (`COLLECT`), name `tala-backend`, `console=True`, `upx=False`, `excludes=["tkinter"]`;
    - `collect_data_files("faster_whisper")` for `assets/silero_vad_v6.onnx`;
    - `collect_all("onnxruntime")`, `collect_all("ctranslate2")` and `collect_all("av")` (PyAV's FFmpeg DLLs);
    - `pyaudiowpatch`, with its `_portaudiowpatch` extension;
    - hidden imports `uvicorn.logging`, `uvicorn.loops.auto`, `uvicorn.protocols.http.auto` and `uvicorn.lifespan.on`;
    - `copy_metadata("tala")`, so `/health` reports the version.
    - Check that python-docx's `templates/default.docx` is inside (pyinstaller-hooks-contrib normally does this). The smoke test proves it. (Corrected by A1: certifi's CA bundle is **not** needed. TLS goes through `truststore` and the Windows certificate store, so `cacert.pem` is correctly absent.)
    - Output goes to `backend/dist/tala-backend/` (`tala-backend.exe` plus `_internal/`). That is the folder electron-builder copies to `resources/backend`.
  - **`build-backend.ps1`:**
    1. Uses `backend\.venv\Scripts\python.exe`.
    2. **Refuses Microsoft Store Python.** If `sys._base_executable` contains `\WindowsApps\`, it exits non-zero with one plain line: use python.org Python, rebuild `.venv`, see the README. It also refuses a Python version outside 3.12–3.14.
    3. Runs `pip install -e ".[build]"`, then `pyinstaller --noconfirm --clean tala-backend.spec`.
    4. Prints the folder size.
    5. Exits non-zero on any failure (`$ErrorActionPreference = 'Stop'`, and checks `$LASTEXITCODE` after each native command).
  - **Keep the PyAV pin `av>=18,<19`.** `test_installed_pyav_can_decode_a_wav_for_faster_whisper` runs in the normal suite, and the smoke test runs the frozen pair.
  - **Smoke test** (`test_bundle_smoke.py`, marked `slow`, skipped unless `TALA_BUNDLE_EXE` points at the built exe):
    1. Temp `TALA_DATA_DIR`, with `settings.json` seeded: `whisper_model: "tiny"` and a temp `output_folder`. No `ANTHROPIC_API_KEY` in the child's environment, so Claude can't be called.
    2. Makes a short speech WAV with Windows TTS (P-c), for example "This is a Tala test meeting about the budget". Seeds one meeting the way a crash leaves it: status `recording`, `mic.capture.wav` and `computer.capture.wav` in its folder.
    3. Starts the exe with `TALA_SESSION_TOKEN`, `TALA_ALLOWED_ORIGIN=app://tala`, `--port 0`, all three pipes, and `windowsHide`. It reads `TALA_PORT=` within 60 s.
    4. `GET /health` returns 200, and its `version` equals `pyproject.toml`'s.
    5. Start-up recovery marked the meeting `transcription_failed` / `RECORDING_INTERRUPTED`.
    6. Downloads `tiny` through the real model download job. That needs internet and proves TLS from the bundle.
    7. `POST /meetings/{id}/transcribe` → `transcript_ready`. `transcript.txt` contains "meeting" (case-insensitive). That proves the VAD onnx, ctranslate2 and PyAV 18 inside the bundle.
    8. `GET /meetings/{id}/export?format=docx` returns a non-empty `.docx`. If export needs a summary, seed summary text into the db first; never call Claude.
    9. `POST /shutdown` → exit code 0 within 30 s.
    10. A second start, then closing stdin → exit within 30 s.
    11. A start with no token exits 2 with a `Tala can't start:` line on stderr. That proves stderr works in the console build.
    12. Nothing appears under the real `Documents\Meeting Notes` or `%LOCALAPPDATA%\Tala`.
- **Done when:**
  - `build-backend.ps1` on python.org Python builds `backend/dist/tala-backend/`, and on a Store Python venv it stops with the plain message.
  - The smoke test passes against the build.
  - `git status` is clean after the build.
  - The folder size is recorded under "Where we stopped".
  - The default `pytest`, `ruff` and `pyright` runs stay green, and the smoke test is skipped when `TALA_BUNDLE_EXE` isn't set.
- **Gates:** Q-P1, R-P1, commit, D-P1.

## P2. Installer

### P2a. App icon (export, not generation)
- **Owner:** `ui-designer`. **Depends on:** none. **May start now.**
- **Does:** exports the existing app-icon frame from `design-system.pen` (two offset rounded lanes, teal Me over berry Others, on a dark tile) as PNG: 256×256, plus 16, 24, 32 and 48 px. This is an **export**, so it doesn't use the free plan's image or SVG generations. Do it in one pen.dev session. Put the files in `frontend/resources/` (P-a), with `icon.png` as the 256 px file.
- **Done when:** the PNGs are committed. The 16 and 32 px sizes still show two separate lanes; if they blur, ui-designer tunes those two sizes by hand in pen.dev.

### P2b. electron-builder config and `npm run dist`
- **Owner:** `frontend-dev`. **Depends on:** P2a for the icon, and P1 for the full `dist`. The config may start now.
- **Files:**
  - `frontend/electron-builder.yml` (new).
  - `frontend/package.json` (`electron-builder` devDependency, `dist` script).
  - `frontend/src/main/index.ts` (`setAppUserModelId`).
  - One Vitest test.
- **Reuses:** `spawnPlan` (the packaged path `process.resourcesPath/backend/tala-backend.exe --port 0`, cwd `resources/backend`, already built), `windowsHide: true` in `src/main/backend.ts`, `requestSingleInstanceLock`, and `build:check`.
- **Does:**
  - **Config:**
    - `appId: io.github.lolillya.tala`, `productName: Tala`;
    - `directories: {buildResources: resources, output: dist}`;
    - `files`: only `out/**` and `package.json`;
    - `asar: true`;
    - `extraResources: [{from: ../backend/dist/tala-backend, to: backend}]`;
    - `win: {target: nsis, icon: resources/icon.png}`. electron-builder makes the `.ico` from the 256 px PNG. If the small sizes come out blurred, ask `architect` before adding an `.ico` tool;
    - `nsis: {oneClick: true, perMachine: false, allowElevation: false, createStartMenuShortcut: true, createDesktopShortcut: false, shortcutName: Tala, deleteAppDataOnUninstall: false, runAfterFinish: true}`. No custom NSIS script that removes files;
    - `electronFuses` as in P-g;
    - no `publish` entry.
  - **`app.setAppUserModelId('io.github.lolillya.tala')`** at the top of main, before `app.whenReady()`. The constant lives in one place. A Vitest test reads `electron-builder.yml` and checks that the `appId` matches it, so toasts show "Tala" and clicking one opens the meeting.
  - **Script:** `"dist": "npm run build:check && powershell -NoProfile -ExecutionPolicy Bypass -File ../backend/scripts/build-backend.ps1 && electron-builder --win nsis --publish never"`.
- **Done when:**
  - `npm run dist` makes `frontend/dist/Tala Setup 0.1.0.exe`. `dist/win-unpacked/resources/` holds `app.asar` and `backend/tala-backend.exe`, and no `app-update.yml`. Record the installer size and the installed size.
  - On the dev PC:
    - the installer runs with **no UAC prompt** and installs under `%LOCALAPPDATA%\Programs\` (record the exact folder name);
    - the Start menu shows **Tala** with the two-lane icon;
    - Tala starts to Ready with **no console window flash**;
    - Task Manager shows `Tala.exe` and `tala-backend.exe` and no `python.exe`.
  - Uninstalling from Settings › Apps removes the program folder and the shortcut. It leaves `%LOCALAPPDATA%\Tala`, `%APPDATA%\Tala` and `Documents\Meeting Notes` untouched.
  - The fuses are confirmed: `Tala.exe` with `ELECTRON_RUN_AS_NODE=1` still opens Tala, not a Node prompt.
  - `git status` is clean after the build.
- **Gates:** Q-P2, R-P2, commit, D-P2.

## P3. Release pipeline

- **Owner:** `backend-dev`. **Depends on:** P1, P2b.
- **Files:** `.github/workflows/release.yml` (new).
- **Does:**
  - **Triggers:** `push: tags: ['v*']` and `workflow_dispatch`. A manual run builds and keeps the installer as a workflow artifact, and makes no release.
  - **Job on `windows-latest`.** `permissions: contents: read` by default; `contents: write` only for the upload step's job.
  - **Steps, in order. The job stops at the first failure.**
    1. `actions/checkout`; `actions/setup-python` with 3.14 (a python.org build, so the Store Python guard passes); `actions/setup-node` with Node LTS and the npm cache.
    2. Version check (P-d): the tag, `frontend/package.json` and `backend/pyproject.toml` must agree. On a manual run, only the last two are compared.
    3. Backend: create `backend\.venv`, `pip install -e ".[dev,build]"`, then `ruff check .`, `ruff format --check .`, `pyright`, and `pytest` (default, not `slow`).
    4. Frontend: `npm ci`, `npm run typecheck`, `npm run lint`, `npm test`. `build:check` runs inside `dist`.
    5. `npm run dist`.
    6. Bundle smoke test: `pytest -m slow tests/test_bundle_smoke.py` with `TALA_BUNDLE_EXE` set. It downloads `tiny` from Hugging Face; the runner has internet.
    7. Tag runs only: `gh release create $TAG --draft --title "Tala $VERSION" --notes "See CHANGELOG.md for what's new."`, with the installer attached. `GH_TOKEN` is the built-in `GITHUB_TOKEN`. Manual runs: `actions/upload-artifact` with the installer.
  - **No secrets.** No signing, no `ANTHROPIC_API_KEY` (every Claude test is faked), no Hugging Face token. Only GitHub's own actions, pinned to a major version.
  - Playwright e2e isn't in this workflow (it needs a display and a gated build). It stays a local gate. Add it later only if it runs headless on the runner without extra tools.
- **Done when:**
  - A manual run on `main` (or a short branch) is green, and the artifact installer installs and starts on the dev PC.
  - The run time is recorded. The repo is private, so Windows minutes count against the account's free monthly Actions quota, at a higher rate than Linux minutes. One run should be well inside it; check the account's billing page once. **Don't add paid runners.**
  - The tag run itself happens in P5, after the user says go.
- **Gates:** Q-P3 (a manual run, read the logs), R-P3 (permissions, no secrets echoed, no third-party actions, no `pull_request_target`), commit.

## P4. QA on the installed build

- **Owner:** `qa-tester` (installs the artifact from P3's manual run), then **the user's real-PC check**. **Depends on:** P3's first green run.
- **Files:** `docs/testing.md`. Extend the existing "Phase 6: PyInstaller console build" line and the Phase 6 notification line (§ Export, folders and notifications) into a "Phase 6: installed build" checklist.
- **Checks** (each a tick box in `docs/testing.md`):
  1. **Fresh Windows profile:** a new local Windows user account (the user's PC runs Windows 11 Home, which has no Windows Sandbox). Download the installer in a browser so it carries the Mark of the Web. SmartScreen shows "Windows protected your PC"; More info → Run anyway installs it with no UAC prompt.
  2. **First start reaches Ready within 60 s with Defender real-time protection on.** Also check once after a reboot. Defender quarantines nothing. If it flags `tala-backend.exe`, stop and tell the lead (risk table).
  3. **No console window** at start, during transcription or at quit.
  4. First run: the Whisper model downloads into `%LOCALAPPDATA%\Tala\models` with progress (internet needed), then record → Stop → **CPU** transcription → Transcript ready. No summary is written before **Generate summary**. Set the API key with Windows' Environment Variables dialog, start Tala from the Start menu, and check that Settings shows the key as set. Generate summary works: **one real Claude call**, as in Phase 5.
  5. With Tala in the background, a **Transcript ready** and a **Summary ready** toast each show the name Tala and the meeting title, and no transcript text. Clicking a toast opens that meeting.
  6. Export each format from the installed build, Word included. Open folder works.
  7. Quit → no `tala-backend.exe` in Task Manager after 30 s. Ending `Tala.exe` in Task Manager → `tala-backend.exe` exits by itself (stdin end-of-file).
  8. Launching Tala a second time focuses the first window. Task Manager shows one `tala-backend.exe`.
  9. Uninstall → the meetings folder, `%LOCALAPPDATA%\Tala` and `%APPDATA%\Tala` are still there. Reinstall → the old meetings are listed and open, and First run doesn't come back.
  10. Installing over a running Tala: the installer asks to close it, or closes it, and the new version starts. No locked-file error from `resources\backend`.
  11. Display scaling at 125 % and 150 %, and the window at 960 × 600: nothing is cut off, and the record controls stay in view.
  12. A Windows user name with a non-ASCII letter (for example `José`), if a test account can be made: the model download and transcription still work from `C:\Users\José\AppData\Local\Tala`.
- **Done when:** qa-tester has ticked 1–3 and 5–12 on its run. The user has ticked all of them on their own PC. Any failure becomes a fix task back to P1 or P2b.

## P5. Docs and release

- **Owner:** `docs-writer`; the lead for the tag. **Depends on:** P2b for drafting; P4 for the release.
- **Files:** `README.md`, `docs/user-guide.md`, `CHANGELOG.md`, `LICENSE` (new), `THIRD_PARTY_NOTICES.md` (new).
- **Does:**
  - **README › Install:**
    - download `Tala Setup 0.1.0.exe` from the repo's Releases page;
    - the SmartScreen step (D2);
    - the installer size and installed size measured in P2b;
    - the first run needs internet once, for the Whisper model (`small` is about 0.5 GB);
    - CPU only for now (D1);
    - Windows 10 or 11.
  - **README › development setup:** a clear warning to use **python.org Python, not Microsoft Store Python**. Store Python gives Python its own microphone switch (Tala then can't find the mic) and redirects Tala's data to `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation...\LocalCache\Local\Tala`. `py -0p` must not show `WindowsApps`. Add `npm run dist` and the release steps (tag `v*` → draft release → publish).
  - **User guide:**
    - install, including SmartScreen;
    - where the program and the data live;
    - uninstall, and what it keeps (D4), with how to remove the data by hand if wanted;
    - remove the "until the installer is ready" notification note.
  - **CHANGELOG** `0.1.0` (dated on release): what Tala does, and the known limits (CPU only, unsigned, no auto-update).
  - **LICENSE:** MIT, copyright holder as the user wants it named.
  - **THIRD_PARTY_NOTICES.md:** the main bundled components and their licenses (Electron/Chromium, PyInstaller bootloader exception, faster-whisper, CTranslate2, ONNX Runtime, PyAV and its **LGPL FFmpeg** DLLs, PortAudio/PyAudioWPatch, FastAPI, uvicorn, anthropic, python-docx). Note that the Whisper model is downloaded, not bundled. LGPL FFmpeg needs this notice. electron-builder already ships Chromium's `LICENSES.chromium.html`.
  - **Release (only when the user says go):**
    1. The lead tags `v0.1.0` on `main` and pushes the tag.
    2. CI creates the draft release.
    3. The user checks the attached installer and publishes it.
  - Wording follows `tala-ui-copy`: "summary", never "minutes"; the name is Tala.
- **Done when:** the README install steps were followed once, word for word, on the fresh profile in P4. The draft release exists with the installer, and the user has published it.

## A1. Architecture doc and packaging notes

- **Owner:** `architect`. **Depends on:** none. **May start now.**
- **Does:**
  - In `docs/architecture.md`:
    - add a "Packaging" component row;
    - add the installed layout: `%LOCALAPPDATA%\Programs\<Tala>\resources\{app.asar, backend\tala-backend.exe}`, `%APPDATA%\Tala` (Electron data) and `%LOCALAPPDATA%\Tala`;
    - add decisions D1–D7 and P-a to P-i, numbered from 33, each with its reason;
    - add the Phase 6 risks.
  - Close the CUDA "open question" line in `docs/packaging-notes.md` (D1).
  - **No contract change:** `/health` already returns `version`.
- **Done when:** both docs point to this plan, and `frontend-dev` and `backend-dev` have been told that nothing in the contract changed.

---

## Gates (after each task: P1, P2, P3, P4)

- **Q (qa-tester):** runs the suites the task touches, checks its "done when" items itself with `verification-before-completion`, and adds the manual lines to `docs/testing.md`.
- **R (code-reviewer):** gives "OK to commit" after `security-and-hardening`. For this phase it checks especially:
  - no API key, token or Hugging Face token in the spec, scripts, workflow or logs;
  - the workflow's permissions are minimal, it uses only GitHub's own actions, and no step echoes the environment;
  - the NSIS config can't delete user data (D4);
  - no update feed or `publish` target (D5);
  - fuses on (P-g), no UPX (P-f);
  - the dev switches are still ignored when packaged;
  - no build output is staged.
- **Commit (lead):** one commit per concern (spec, build script, smoke test, builder config, icon, workflow, each doc), files staged by name, no Claude attribution.
- **D (docs-writer):** P5's items, plus a CHANGELOG line per task.

## Risks this plan carries

| Risk | Where it's handled |
|---|---|
| Defender flags or slows the unsigned PyInstaller exe (a common false positive) | One-folder build, no UPX (P-f); P4 check 2 with Defender on. If flagged, Microsoft has a free file-submission page for false positives. Submitting uploads the exe and may need a Microsoft account sign-in, so **ask the user first**. A paid certificate is out of scope (D2). |
| SmartScreen warning scares the user | User guide and README explain "More info → Run anyway" (D2, P5) |
| PyInstaller misses a DLL or data file; this shows only at run time | P1 smoke test runs the real path in the frozen exe, locally and in CI |
| Installer size larger than expected (estimate 200–300 MB without CUDA) | P2b records the real installer and installed sizes; README states them. If it's far above the estimate, look for a stray big package in `_internal/` before shipping. |
| First run has no internet, so no Whisper model | Existing `NO_INTERNET` / `MODEL_DOWNLOAD_FAILED` states; README and user guide say the first run needs internet once |
| CPU transcription is slow on older PCs | D1 accepted; `tiny`/`base` in Settings and "Use base model"; GPU download post-MVP |
| Build made from Store Python | `build-backend.ps1` refuses it; CI uses `setup-python`; README warning |
| PyAV 19 comes back through an unpinned build | `av>=18,<19` pin; the PyAV decode test in the normal suite; the smoke test in CI |
| Uninstall or reinstall deletes meetings | D4, `deleteAppDataOnUninstall: false`, no custom NSIS removal, R check, P4 check 9 |
| A later schema change breaks 0.1.0 users' history | P-e: V1 is frozen after the tag; changes become migrations |
| Dev app and installed app share `%LOCALAPPDATA%\Tala` and Electron's data | Accepted: the single-instance lock keeps them from running at once. Developers who need a separate history set `TALA_DATA_DIR`. A dev build with a newer schema makes the installed one refuse `tala.db` ("from a newer Tala"), so don't test unreleased migrations on the real data folder. |
| Installing over a running Tala hits a locked `tala-backend.exe` | P4 check 10; the backend exits on stdin end-of-file when Electron closes |
| Non-ASCII user folder breaks a native library's paths | P4 check 12 |
| Version mismatch between tag, frontend and backend | P-d workflow check |
| Actions minutes on a private repo | One Windows job per release, within the free quota; no paid runners (P3) |
| Release published by mistake | Draft only; the user publishes; the lead tags only on the user's word |
