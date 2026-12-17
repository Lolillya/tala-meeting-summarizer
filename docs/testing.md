# Testing Tala

## Automated suites

| Suite | Where | Run |
|---|---|---|
| Frontend logic and components (Vitest + RTL, placeholder API) | `frontend/src/**/*.test.ts(x)` | `cd frontend && npm test` |
| Lint and types | `frontend/` | `npm run lint`, `npm run typecheck` |
| End to end in the real Electron window (Playwright `_electron`): the placeholder suite with `TALA_NO_BACKEND=1`, plus `backend-lifecycle.spec.ts` and `full-flow.spec.ts` on the real backend with fake audio, Whisper and Claude (`backend/tests/e2e_server.py`, needs `backend/.venv`) | `e2e/tests/` | `cd frontend && npm run build:e2e`, then `cd e2e && npx playwright test` |
| Backend (pytest) | `backend/tests/` | see `.claude/skills/tala-test-mocks` |

Notes:
- **Drive-letter case.** A shell opened in `c:\...` (lower-case drive) used to make Vitest load React twice (57 tests failed with "Invalid hook call"). `npm test` now runs `frontend/scripts/vitest.mjs`, which switches to the real path first. Checked on 2026-11-29 with an explicit `cwd`: `npm test` gives the same 13 files and 139 tests from `c:\` and `C:\`, and `npm test -- <file>` passes arguments through. Calling `npx vitest` directly from `c:\` still breaks component tests, so use `npm test`.
- The e2e suite also runs the IPC checks with Electron started from a lower-case `c:\...` path (`hardening.spec.ts`), because the main process compares page paths and a case mismatch once refused every IPC call without any error.
- The e2e suite starts one Electron window per test, so a full run takes 15 to 20 minutes on a busy PC. Run one file while working: `npx playwright test meetings`.
- `@playwright/test` is pinned to 1.55.1 in `e2e/package.json`. Run `npm audit` in `e2e/` after changing it.
- Window size: the window uses `useContentSize`, so 960 x 600 is the content area. Windows rounds it up by 1 px at 125% scaling (961 x 601).
- The e2e suite launches `frontend/node_modules/electron/dist/electron.exe`. If it is missing, run `node install.js` inside `frontend/node_modules/electron`.
- Set `TALA_SHOTS` to a folder to choose where screenshots go (default `e2e/shots`).
- Tests use the in-memory fake in `frontend/src/api/fake/` or `frontend/src/renderer/test/stub-api.ts`. No audio hardware, Whisper, Claude or network.
- Known open bugs are written as `it.fails` / `test.fail`. Remove the marker when the bug is fixed.

## Manual checklist (real Windows PC only)

Run before each release, on Windows 10 and 11 if possible. Tick consent every time.

**Real call audio**
- [ ] Join a Teams call, play a colleague's voice. "Computer audio" meter moves in the sound check and while recording.
- [ ] Same with Zoom and Meet in a browser.
- [ ] Speak into the mic. "Your mic" meter moves. After the meeting, Me and Others lines are in the right lanes.

**Headphones vs. speakers**
- [ ] Headset: computer audio is captured, no echo of the colleague on the Me track.
- [ ] Laptop speakers: the colleague's voice leaks into the mic; the transcript still reads sensibly.
- [ ] Unplug the headset mid-recording: Tala keeps recording and shows no crash.
- [ ] No speakers or headset at all: "Tala can't hear your computer audio" appears, Try again works after plugging in.

**Microphone privacy setting**
- [ ] Settings > Privacy > Microphone: turn off access for desktop apps. Tala shows "Windows is blocking your microphone"; Start recording stays off.
- [ ] "Open settings" opens that Windows page. Turn access back on, press Try again, Start recording works.
- [ ] Mute the mic switch on a headset: "Your mic is silent" appears within a few seconds; "Open sound settings" opens Sound.

**GPU vs. CPU (Phase 5+)**
- [ ] A PC without an NVIDIA GPU transcribes on CPU and finishes, with progress moving.
- [ ] A PC with CUDA uses the GPU and is clearly faster.

**Window and display**
- [ ] Resize to the 960 x 600 minimum: no sideways scroll, Start/Stop recording always in view.
- [ ] Below 1100 px wide the sidebar is the 56 px icon rail.
- [ ] 125% and 150% Windows display scaling look right.
- [ ] Theme: Light, Dark, Match Windows. Change Windows between light and dark while Tala is open; Match Windows follows. The title bar matches.

**Consent and privacy**
- [ ] Start recording cannot be pressed without the consent box, with the mouse or the keyboard.
- [ ] Task Manager / Resource Monitor: no network traffic from Tala while recording and transcribing.
- [ ] Nothing is sent to Claude until Generate summary is pressed.

**Screen reader and keyboard**
- [ ] Narrator reads "Recording", "Saving audio" and the alerts when they appear.
- [ ] The whole Record screen can be used with the keyboard alone.

**Export, folders and notifications (Phase 5)**
- [ ] Export a finished meeting as PDF (**Export**, then **PDF**), and open it in a PDF reader. Check that **Overview** comes first and reads as it does on screen, that the action-item table is complete with no cut-off text, and that page breaks fall between sections, not inside a table row or a heading. Check that there is no sidebar, no tabs and no buttons, and that it uses light colours even with Tala in the Dark theme.
- [ ] For each format (Markdown, Word, PDF, Plain text), press **Export**, then **Cancel** in the Save dialog. No file is written.
- [ ] Press **Open folder** on a meeting. The meeting's folder opens in File Explorer. Then move that folder and press **Open folder** again: Tala says "Tala can't find this meeting's folder. It may have been moved or deleted."
- [ ] **Settings**, then **Change**: the Windows folder picker opens, and the chosen folder appears in the **Folder** box.
- [ ] Real Windows notification (Phase 6 installed build only; check `docs/packaging-notes.md` first). With Tala in the background, let a summary finish. A **Summary ready** notification appears with the meeting title, and no transcript text. Click it: Tala comes to the front and opens that meeting. Repeat with a transcript (**Transcript ready**).
- [ ] No notification appears while Tala's window is in front.

## Backend (Phase 3): manual Windows checks

The automated backend suite fakes the microphone, speakers, Whisper and Claude. These checks need a real Windows PC. Until Electron starts the backend (Phase 5), you drive the backend by hand. Run them once, and tick consent every time (`consent_confirmed: true`).

**Set up (PowerShell, from `backend\`)**

```powershell
$env:TALA_SESSION_TOKEN = -join ((48..57 + 97..122) | Get-Random -Count 40 | ForEach-Object { [char]$_ })
$env:TALA_ALLOWED_ORIGIN = "app://tala"
$env:ANTHROPIC_API_KEY = "<your key>"          # leave it out for the "no key" checks
.venv\Scripts\python.exe -m tala --port 0      # prints TALA_PORT=<n> and keeps running
```

In a second window (replace `<n>`):

```powershell
$h = @{ Authorization = "Bearer $env:TALA_SESSION_TOKEN" }; $api = "http://127.0.0.1:<n>/api/v1"
Invoke-RestMethod "$api/status" -Headers $h                                   # state of the backend
Invoke-RestMethod "$api/devices" -Headers $h                                  # mic and computer audio
$m = Invoke-RestMethod -Method Post "$api/recordings" -Headers $h -ContentType application/json -Body '{"title":"Test call","consent_confirmed":true}'
Invoke-RestMethod -Method Post "$api/recordings/current/stop" -Headers $h     # Stop recording
Invoke-RestMethod "$api/meetings/$($m.meeting_id)" -Headers $h               # status, error, tracks, files
Invoke-RestMethod -Method Post "$api/meetings/$($m.meeting_id)/summary" -Headers $h -ContentType application/json -Body '{}'   # Generate summary
curl.exe -N -H "Authorization: Bearer $env:TALA_SESSION_TOKEN" "$api/events"  # live events (progress, levels, warnings)
```

**Where results show**
- **API:** the responses above. Error answers have `error.code` and a plain `message`.
- **Events:** the `/events` window (`job.progress`, `job.failed`, `recording.warning`, `audio.levels`).
- **Files:** the meeting folder in `Documents\Meeting Notes\<date time title>\` (`mic.wav`, `computer.wav`, `transcript.txt`, `summary.md`).
- **Log:** `%LOCALAPPDATA%\Tala\logs\tala.log`. It must never contain your API key, the session token, a `?token=` value or a traceback.

### Real calls and audio

- [ ] **Teams or Zoom call, headphones (echo removal).**
  - Steps: join a real call with a headset, start a recording, talk for about 2 min while a colleague talks back, stop, then wait for the status to reach `transcript_ready`.
  - Expect: Me lines are only your voice and Others lines only the colleague's. No Others sentence is repeated on the Me side.
  - Shows in: `GET /meetings/{id}/transcript` and `transcript.txt`.
- [ ] **Same call, laptop speakers (echo removal).**
  - Steps: unplug the headset, use the laptop speakers and mic, and repeat.
  - Expect: the colleague's voice leaks into your mic, but the transcript has no duplicated Me copy of Others lines, and each speaker still reads in the right track.
  - Shows in: the transcript. Note anything dropped or duplicated.
- [ ] **Echo rule limit (known).**
  - Steps: on speakers, say short replies such as "yes" or "okay" while the colleague is mid-sentence.
  - Expect: a few short interjections may be dropped as echo. This is a known limit. Write down how often it happens and whether the meaning is lost. The raw Whisper segments are kept in the database.
  - Shows in: the transcript compared with what you said.
- [ ] **No output device, then a headset switched mid-call.**
  - Steps: (1) disable your speakers in Windows Sound settings, check `/devices`, then start a recording. (2) Enable them again, start a recording on speakers, and plug in or switch to a headset halfway through the call. Stop after 2 min.
  - Expect: (1) computer audio is `not_found`, and the recording starts with a `NO_COMPUTER_AUDIO` warning and records the mic only. (2) The recording keeps going with no crash. The two tracks stay in sync: a phrase you say after the switch lines up in time with the colleague's reply.
  - Shows in: `warnings` in the start response, the `recording.warning` event, and `computer.wav` having the same length as `mic.wav` within about 1 s.
- [ ] **Chromium audio playback.**
  - Steps: open `http://127.0.0.1:<n>/api/v1/meetings/<id>/audio/me?token=<token>` in Edge or Chrome. Play it and drag the position slider.
  - Expect: it plays and seeks without restarting from the beginning (the backend answers `206` for ranges).
  - Shows in: the browser player.

### Microphone and Windows settings

- [ ] **Microphone access turned off in Windows.**
  - Steps: Settings > Privacy & security > Microphone: turn off "Let desktop apps access your microphone" (then repeat with the main "Microphone access" switch off). Call `/devices`, then try to start a recording and a sound check.
  - Expect: `microphone.state` is `blocked`. Starting a recording or a sound check answers `409 MICROPHONE_BLOCKED` with a message that says to turn on microphone access, and no meeting folder is created. After you turn access back on, `/devices` shows `ok` and a recording starts.
  - Shows in: the API answer and an unchanged `Meeting Notes` folder.
- [ ] **A policy or a driver that blocks the mic.**
  - Steps: if you have a PC with a policy that blocks the mic, or a headset with a hardware mute switch, start a recording.
  - Expect: either `MICROPHONE_BLOCKED` at start, or a `MIC_SILENT` warning within a few seconds of the start.
  - Shows in: the start answer or the `recording.warning` event.
- [ ] **Sound check.**
  - Steps: `POST /soundcheck`, speak, play a sound, and watch `/events`. Leave it for 60 s without another `POST`. Repeat, and start a recording while it runs.
  - Expect: `audio.levels` events with `source: "soundcheck"` move with your voice and the sound. No `.wav` file appears anywhere. It stops by itself after about 60 s (`soundcheck.stopped`, reason `timeout`) and when a recording starts (reason `recording_started`). The Windows "microphone in use" icon in the taskbar goes away after it stops.
  - Shows in: `/events`, the taskbar icon and the `Meeting Notes` folder.

### GPU, CPU and models

- [ ] **CPU only.**
  - Steps: on a PC without an NVIDIA GPU, transcribe a 5 min recording with `small`.
  - Expect: it finishes, with `job.progress` rising per track, and the status ends `transcript_ready`.
  - Shows in: `/events` and the transcript.
- [ ] **NVIDIA GPU.**
  - Steps: on a PC with an NVIDIA GPU, transcribe the same recording.
  - Expect: it finishes, clearly faster than on CPU. If the CUDA libraries are missing, Tala falls back to CPU and still finishes (no `TRANSCRIPTION_ERROR`).
  - Shows in: the time taken, Task Manager GPU usage and the transcript.
- [ ] **Real `tiny` model download, with progress.**
  - Steps: start the backend with a new, empty `TALA_DATA_DIR`, then `POST /models/whisper/tiny/download` and watch `/events`.
  - Expect: `job.progress` with `kind: "model_download"` rises from 0 to 100 and never goes backwards (the download tool may report in big steps). Then `job.done`, and the files are under `<data dir>\models`. After `PATCH /settings` with `{"whisper_model":"tiny"}`, `GET /status` shows `whisper_model_ready: true`.
  - Shows in: `/events`, `GET /status` and the `models` folder.
- [ ] **Download interrupted by a dropped connection.**
  - Steps: start the `tiny` (or `base`) download, then turn Wi-Fi off halfway. Turn it on again and repeat the request.
  - Expect: `job.failed` with `NO_INTERNET` (or `MODEL_DOWNLOAD_FAILED`), a plain message, and no half-downloaded model folder left. The second request downloads from the start and finishes.
  - Shows in: `/events`, the `models` folder and `GET /status`.
- [ ] **"Use base model" after an out-of-memory failure.**
  - Steps: choose `large-v3` with `PATCH /settings` on a PC with 8 GB of RAM or less (or fill the RAM with other programs), then transcribe a 30 min recording until it fails. Then send `POST /meetings/{id}/transcribe` with `{"whisper_model":"base"}`.
  - Expect: the first run ends `transcription_failed` with `WHISPER_OUT_OF_MEMORY`, naming the track and percent, and the audio is kept. The base run downloads `base` if needed, ends `transcript_ready`, and your Settings still say `large-v3`.
  - Shows in: `GET /meetings/{id}` (`error`, `tracks`) and `GET /settings`.

### Long recordings and data safety

- [ ] **One-hour recording.**
  - Steps: record for 1 hour (a video call or a podcast playing is fine), then stop. Time how long `stopping` lasts.
  - Expect: `mic.wav` and `computer.wav` are each about 115 MB. Saving takes seconds, not minutes. The backend's memory stays flat in Task Manager. Transcription finishes, search finds a word from the end of the meeting, and playback seeks to the last minute.
  - Shows in: `GET /meetings/{id}` (`files`, `duration_s`), Task Manager and `GET /meetings?q=<word>`.
- [ ] **Recording while another meeting transcribes.**
  - Steps: start a transcription of a long meeting, then start a new recording while it runs. Listen to the new `mic.wav` and `computer.wav` afterwards.
  - Expect: no dropouts, clicks or gaps in the new recording, and its length matches the wall-clock time. If you hear dropouts, report them: this is the one case the plan may need to revisit.
  - Shows in: the new audio files.
- [ ] **Backend killed during a recording, then restarted.**
  - Steps: start a recording, speak for 1 min, then end the `python.exe` process in Task Manager. Start the backend again.
  - Expect: the meeting is `transcription_failed` with `RECORDING_INTERRUPTED` and `recorded_s` close to 60. The audio is kept and opens in a media player. `POST /meetings/{id}/transcribe` ("Transcribe now") converts and transcribes it. Nothing is sent to Claude.
  - Shows in: `GET /meetings/{id}` and the meeting folder (`*.capture.wav`).
- [ ] **Backend killed during a transcription and during a summary.**
  - Steps: kill the process while a transcription runs, then restart. Repeat while a summary is being written (with an earlier summary already saved).
  - Expect: `TRANSCRIPTION_INTERRUPTED` for the first and `SUMMARY_INTERRUPTED` for the second. The audio, the transcript and the earlier summary are all still there, byte for byte. Nothing restarts on its own.
  - Shows in: `GET /meetings/{id}` and the meeting folder.
- [ ] **Nearly full disk.**
  - Steps: in Disk Management create a 3 GB virtual disk (VHD), format it, and set `output_folder` to a folder on it with `PATCH /settings`. (1) Fill it until less than 2 GB is free and start a recording. (2) Free about 2.5 GB, start a recording, then fill the disk while it runs.
  - Expect: (1) `507 DISK_FULL` with `free_bytes` and `required_bytes`, and no meeting is created. (2) The recording stops on its own (`recording.stopped` with reason `disk_full`), keeps everything written so far, and still moves on to transcription.
  - Shows in: the API answer, `/events` and the folder on the VHD.
- [ ] **Delete while a file is open.**
  - Steps: play a meeting's `mic.wav` in a media player, then `DELETE /meetings/{id}`. Close the player and delete again. Repeat with an extra file of your own (for example `notes.docx`) in the meeting folder.
  - Expect: the first delete answers `FILE_IN_USE` and removes nothing. After you close the player, delete works. A file you added stays, together with its folder.
  - Shows in: the API answer and Explorer.
- [ ] **Meeting title with special characters.**
  - Steps: record with the title `Q4 / budget: what? *draft*`, and another with a very long title (200 characters).
  - Expect: the recording and its folder are created with a Windows-safe name, and the title keeps its original characters in `GET /meetings/{id}`.
  - Shows in: Explorer and the API.

### Summary, privacy and network

- [ ] **Generate summary without an API key.**
  - Steps: start the backend with no `ANTHROPIC_API_KEY`, then press Generate summary on a `transcript_ready` meeting.
  - Expect: `409 API_KEY_MISSING`, no job, and the meeting stays `transcript_ready`. `GET /status` shows `api_key_set: false`.
  - Shows in: the API answer and `GET /meetings/{id}`.
- [ ] **Generate summary offline.**
  - Steps: with a valid key, turn Wi-Fi off, then Generate summary. Turn it on and try again.
  - Expect: the meeting ends `summary_failed` with `NO_INTERNET`, and the audio and transcript are kept. After you reconnect, Try again works and the status becomes `done`.
  - Shows in: `/events` (`job.failed`) and `GET /meetings/{id}`.
- [ ] **Wrong key, and a slow Claude.**
  - Steps: (1) start with a made-up `ANTHROPIC_API_KEY`. (2) Optional: block `api.anthropic.com` with a Windows Firewall rule that drops packets, then Generate summary.
  - Expect: (1) `summary_failed` with `API_KEY_INVALID`. (2) `summary_failed` with `CLAUDE_TIMEOUT` after about 3 min, and the message says "within 3 minutes". The transcript is kept in both cases.
  - Shows in: `GET /meetings/{id}` (`error`).
- [ ] **A real summary is honest, and only sent on request.**
  - Steps: open Resource Monitor > Network and watch the Python process. Record and transcribe a short real meeting, wait 2 min, then press Generate summary.
  - Expect: no internet traffic from Tala until Generate summary. Afterwards, one connection to Claude, with a size close to the transcript text, not the audio. The summary starts with Overview, writes **Unassigned** and **Not stated** for owners and dates nobody said, and invents no names, dates or numbers. A failed Regenerate keeps the earlier summary.
  - Shows in: Resource Monitor and `summary.md`. (This uses a little of your API credit.)
- [ ] **Local only.**
  - Steps: with the backend running, run `netstat -ano | findstr <n>`, and try to open `http://<this PC's LAN address>:<n>/api/v1/health` from a phone on the same Wi-Fi.
  - Expect: the port listens on `127.0.0.1` only, the phone cannot connect, and Windows Firewall shows no prompt.
  - Shows in: `netstat` and the phone.
- [ ] **Secrets stay out of the log.**
  - Steps: after the checks above, search `tala.log` for your API key, the session token and `token=`.
  - Expect: none found, and no `Traceback`.
  - Shows in: `%LOCALAPPDATA%\Tala\logs\tala.log`.
- [ ] **Export.**
  - Steps: for a finished meeting, download `format=docx`, `md` and `txt`, then call `POST /meetings/{id}/export/save`. Open the `.docx` in Word. Repeat the save while `summary.docx` is open in Word.
  - Expect: Word opens it with no repair prompt, with the Overview heading and the action-item table. The `.txt` has no `#`, `|` or `**`. With the file open, the save answers `FILE_IN_USE` and writes neither file.
  - Shows in: Word and the meeting folder.

### Shutdown and quit

- [ ] **Ctrl+C during a recording.**
  - Steps: start a recording, speak for 30 s, then press Ctrl+C in the backend console.
  - Expect: the process exits cleanly (code 0) within about 25 s. Both `mic.wav` and `computer.wav` are saved and closed. After the next start the meeting is `transcription_failed` with `TRANSCRIPTION_INTERRUPTED` (the transcription had not finished), and Transcribe now works. The audio is kept.
  - Shows in: the console, the meeting folder and `GET /meetings/{id}`.
- [ ] **`POST /shutdown` during a recording (what Electron's quit does).**
  - Steps: start a recording, then `POST /shutdown`.
  - Expect: `202 {"stopping_recording": true}`, and the process exits on its own within 30 s. Both WAV files are closed and converted.
  - Shows in: the API answer and the meeting folder.
- [ ] **Ctrl+Break (known limit, development only).**
  - Steps: start a recording and press Ctrl+Break.
  - Expect: it skips the clean shutdown. After the next start the meeting is recovered as `RECORDING_INTERRUPTED` with the audio kept.
  - Shows in: `GET /meetings/{id}`.
- [ ] **Quit while audio plays in the browser.**
  - Steps: play a meeting's audio in Edge or Chrome (see "Chromium audio playback"), keep `/events` open, then `POST /shutdown` while it plays.
  - Expect: the backend still exits within 30 s. An open audio or event stream does not hold it up.
  - Shows in: the console and Task Manager.
- [ ] **Closing stdin (Electron died).**
  - Steps: start the backend from a program that gives it a pipe for stdin, then close the pipe during a recording.
  - Expect: the same clean shutdown as `POST /shutdown`.
  - Shows in: the process exit and the meeting folder.

### Later phases

- [ ] **Phase 5: Electron starts and stops the backend** (automated in `backend-lifecycle.spec.ts`; check once by hand on a real PC). Electron reads `TALA_PORT=<n>`, waits up to 60 s for `/health`, calls `POST /shutdown` on quit and asks before quitting during a recording. A second Tala window does not start a second backend (`requestSingleInstanceLock`). The window loads from `app://tala`, not `file://` (a `file://` page is refused on purpose).
- [ ] **Phase 6: PyInstaller console build.** In the installed build, stdin and stdout exist (a `--noconsole` build breaks `TALA_PORT` and the stdin watcher). The first start, including an antivirus scan, reaches `/health` within 60 s. Transcription works from the bundle (it needs `silero_vad_v6.onnx` and onnxruntime), the model downloads to `%LOCALAPPDATA%\Tala`, and a PC with no NVIDIA libraries falls back to CPU.
- [ ] **Phase 6: installed build** (`docs/plans/phase-6-packaging.md`, P4). Build under test: CI artifact `Tala Setup 0.1.0.exe`, sha256 `a5309793a087d4f62fb732ee72d654180a867ed06a959e949f6ea6b45511419a`, installed per-user at `%LOCALAPPDATA%\Programs\tala`. "QA" = qa-tester on the developer PC (Windows 11 Home, 125 % scaling, Defender real-time protection on), 2026-12-02. "User" = still to do on your own PC.
  - [ ] **1. Fresh Windows profile, browser download, SmartScreen.** User. QA could not: needs a new Windows user and a browser download. Note: the copy of the installer in Downloads **has** a `Zone.Identifier` (ZoneId=3), so it does carry the Mark of the Web; QA ran a copy through `CreateProcess` (no shell prompt), so SmartScreen was not exercised. The installer is unsigned (`NotSigned`).
  - [x] **2. Ready within 60 s, Defender quiet.** QA: passed. Backend listening on `127.0.0.1` about 4.7-5.1 s after launching `Tala.exe` (two runs). `Get-MpThreatDetection` shows only the old `PUABundler:Win32/uTorrent_BundleInstaller` hit from 2026-11-29 (`btweb_installer.exe`, not Tala); nothing new. User (2026-12-18): no issues after a restart.
  - [x] **3. No console window.** QA: passed for start and quit. `EnumWindows` polled every few ms from launch to listening and through quit: the only visible window owned by `Tala.exe`, `tala-backend.exe` or its `conhost.exe` was `Chrome_WidgetWin_1` (Tala's own window). A hidden `conhost.exe` is a child of `tala-backend.exe` (normal for a console exe started with `windowsHide`). User (2026-12-18): no console flash during a real transcription.
  - [x] **4. First run end to end.** User (2026-12-18): passed on real meetings. A real recording, transcription, and a Claude summary returned (the user saw Claude Sonnet 5.5 at medium effort). The real `%LOCALAPPDATA%\Tala` has no `models` folder yet, so the Whisper download will happen on this PC. Download with progress, record, Stop, CPU transcription, Transcript ready, no summary until **Generate summary**, API key set through the Environment Variables dialog and shown as set in Settings, one real Claude call.
  - [x] **5. Toasts.** User (2026-12-18): passed; clicking Transcript ready and Summary ready opens the meeting. Needs a real transcript and summary: a **Transcript ready** and a **Summary ready** toast with the name Tala and the title, no transcript text; click opens that meeting.
  - [x] **6. Exports and Open folder.** User (2026-12-18): passed; every export works, Word included, and Open folder works. QA did not export: it would write files into the user's meeting folders.
  - [x] **7. Quit and kill leave no backend.** QA: passed. Close window: `Tala.exe` and `tala-backend.exe` both gone in 1.5-1.7 s. `Stop-Process -Force` on the main `Tala.exe` only: `tala-backend.exe` gone in 0.3 s (stdin end-of-file).
  - [x] **8. Second launch.** QA: passed. The second `Tala.exe` exited with code 0 within 15 s; still exactly one `tala-backend.exe` and one main `Tala.exe`. The first window coming to the front was not seen by eye: **User** can glance at it.
  - [x] **9. Uninstall keeps data; reinstall lists the old meetings.** User (2026-12-18): passed; the meeting summary and recording were still there after uninstall and reinstall. Earlier QA notes: QA did not uninstall (the user did that in P2b). After the install over the old build, `Documents\Meeting Notes` (2 folders), `%LOCALAPPDATA%\Tala\tala.db` (65536 bytes, unchanged) and `%APPDATA%\Tala` were untouched. **The installed Meetings screen shows "No meetings yet"**: the real `tala.db` holds no meetings. The two test meetings live in the database the old dev backend wrote under Microsoft Store Python's redirected folder (`%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.13_*\LocalCache\Local\Tala`), so this is a dev-PC artifact, not an installer bug. A clean check needs a meeting recorded with the installed build, then an uninstall and reinstall (User).
  - [x] **10. Install over a running Tala.** QA: passed. With Tala running (main plus backend), `Tala Setup 0.1.0.exe /S` exited with code 0 after 52 s, no error dialog, the old processes were closed, `Tala.exe` and `resourcesackend` were replaced, and the new build started and reached listening. The silent install does not relaunch Tala by itself. The interactive "please close Tala" wording was not seen: **User** can check once.
  - [x] **11. Display scaling and 960 x 600.** User (2026-12-18): no display-scaling issues (scale level not stated; the 20 x 20 px button below is still unidentified). QA at **125 %** (the PC's own setting): the window clamps at 960 x 600, the sidebar is the icon rail, no horizontal scroll, the record button and consent box stay in view. **150 %: User** (QA must not change Windows settings). One 20 x 20 px button was reported as under the 32 px target size on the Record screen (not identified; recheck by hand).
  - [ ] **12. Non-ASCII user name.** User, if a test account such as `José` can be made. Not possible for QA (no account changes).
  - Extras seen: Start-menu shortcut `Tala.lnk` points to `Tala.exe` with its own icon; `LICENSE.txt` (MIT) and `THIRD_PARTY_NOTICES.md` sit next to `Tala.exe`; no `ERROR` or `Traceback` lines and no `sk-ant` text in `%LOCALAPPDATA%\Tala\logs\tala.log`.
  - **Left to the user:** 1, 12, plus the glance at the window in 8 and the installer's close prompt in 10.
