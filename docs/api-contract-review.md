# Review of `docs/api-contract.md` (DRAFT v0.1)

> **Status:** Applied in `docs/api-contract.md` **v1.0** on 2026-11-28 (Task 0), together with the user's answers below. This review is now history; the contract is the source of truth.
> **Reviewer:** `architect`. **Checked against:** `.claude/CLAUDE.md`, `prototype/meeting_recorder.py`, the 25 screens in `docs/designs/`.
> **Applied in:** Task 0 of `docs/plans/phase-3-backend.md`. Build against `docs/api-contract.md` v1.0, not this file.

## Proposed changes

"§" is the contract section (line numbers in v0.1). "Proto" is `prototype/meeting_recorder.py` lines.

| # | Change | Contract | Proto |
|---|---|---|---|
| 1 | **Split the job into `transcribe` and `summary`.** Stopping a recording starts transcription only; it ends in `transcript_ready`. Claude runs only on `POST /meetings/{id}/summary` (Generate or Regenerate). Statuses: `recording`, `stopping`, `transcribing`, `transcription_failed`, `transcript_ready`, `writing_summary`, `summary_failed`, `done`. Drop `needs_api_key` as a meeting status (it is `transcript_ready` plus `api_key_set: false`). Crash recovery: on start-up, meetings left in `recording`, `stopping`, `transcribing` or `writing_summary` move to a failed state with a plain reason; nothing restarts on its own. | §3 MeetingStatus (84–88), Job `kind` (161), §4 Recording stop (218), `/process` and `/minutes` (234–235) | `process_meeting` 645–653 chains transcribe and summary; split into `transcribe_meeting` 588–629 and `summarize_meeting` 632–642 |
| 2 | **"Summary" everywhere.** `summary_markdown`, `summary_model`, `has_summary`, `writing_summary`, `/summary`. Files: `mic.wav`, `computer.wav`, `transcript.txt`, `summary.md`. The prompt's first heading becomes `## Overview`. | §2 `API_KEY_MISSING` (67), §3 (86–123, 161–176), §4 (228, 235) | `system.wav` 268, 592; `minutes.md` 640; prompt 489–513 (`## Summary` 500); header text 554–568 |
| 3 | **Per-track progress and stats.** A transcribe job reports each track (`me`, `others`) with state, percent and word count, so "Your mic transcribed · 1,812 words" and "Stopped at 41%" can be shown. The meeting carries talk time per track for "Who talked", the Files list with sizes, and the Whisper model used. | §3 Job (144–164), Meeting (104–127) | `transcribe_track` 412–431 already reports per-track % |
| 4 | **Speaker is `me` or `others`.** Drop `"speaker"` and `speaker_label`: transcripts always show Me and Others; `your_name` goes only into the summary prompt (as the Settings screen says). Save segments with end times. | §3 TranscriptSegment (129–142) | Speakers keyed by label strings 594–596, 615–619 (breaks on rename); `Segment` has `end` 351–356 but `format_transcript` 481–482 drops it |
| 5 | **Device states and sound check.** `/devices` returns each source as `ok`, `not_found` or `blocked`. Blocked mic = the Windows ConsentStore registry `Value` is `Deny` (user, desktop-apps or machine level). Add `/soundcheck` (live levels, nothing written, stops on its own). | §4 Audio devices (203–207), §2 warnings (73–78) | `find_devices` 193–210, `_try_open` 229–247, warnings 261–281 |
| 6 | **Simpler recording session.** One current recording; notes typed during the meeting are saved through the meeting's `PATCH`; a `stopping` state covers finalizing and converting the files; `DISK_FULL` refuses start when space is low and stops cleanly (audio kept) if the disk fills. | §4 Recording (209–222) | `Recorder.stop` 308–323, `TrackWriter.close` 168–178 |
| 7 | **Full error codes, with timestamps.** Add at least `MICROPHONE_BLOCKED`, `NO_COMPUTER_AUDIO`, `DISK_FULL`, `WHISPER_OUT_OF_MEMORY` (with track and percent), `SILENT_RECORDING`, `NO_SPEECH`, `RECORDING_INTERRUPTED`, `CLAUDE_TIMEOUT`, `API_KEY_INVALID`, `NO_INTERNET`. Stored errors carry `at`. Claude timeout at least 120 s. | §2 (57–78) | Errors at 253–255, 293–295, 600–605, 625–626, 536–540; no timeout at 541–550 |
| 8 | **Delete removes everything** (audio, transcript, summary, folder); refused while recording or a job runs. **Export** md, docx, pdf, txt. **Open folder** is done by Electron from `folder_path`, not the backend. | §4 DELETE `delete_files` (231), export (236) | `os.startfile` 815–820, 841–842 |
| 9 | **Settings trimmed to the screens:** `your_name`, `whisper_model`, `language`, `claude_model`, `output_folder`, plus read-only `api_key_set`. Drop `others_label`, `whisper_device` (always auto), `remove_echo` (always on), `keep_audio` (always keep), `minutes_language` (see Q2). Add a Whisper **model download job**. | §3 Settings (166–181), §4 Settings (194–201), `/status` (192), `MODEL_DOWNLOAD_FAILED` (69) | `DEFAULT_CONFIG` 42–66; download hidden inside `load_whisper` 362–392 |
| 10 | **Cut** imports and paging. **Keep** `q`, backed by SQLite FTS5. Audio URLs accept `?token=` (an `<audio>` element can't send headers) and the token is never logged. CORS never allows the `"null"` origin. | §4 Imports (238–244), `/meetings` paging (228), auth (22–29) | `import_audio_file` 656–670, `--file` 873, 884–886 |

## Open questions (answered by the user, 2026-11-28)

1. **Import:** **cut from v1.** No import endpoint; the prototype's `--file` is not carried over.
2. **Summary language:** **always English.** No Summary language setting, no design change.
3. **Export › "Save to the meeting folder":** **writes `summary.docx` and `summary.txt`** next to `summary.md`. PDF is made by Electron.
4. **Python version:** **3.12–3.13** (`requires-python = ">=3.12,<3.14"`). CLAUDE.md updated.

## Risks

- **Blocked-mic detection.** The registry can say "Allow" while a group policy or driver still delivers silence, and opening the stream can succeed with all-zero data. Check the registry first, then treat a mic that is exactly zero for the first 2 s as a warning. Verify on a real PC (manual checklist).
- **WAV crash recovery.** If Tala or Windows crashes mid-recording, the WAV header sizes are never written and the file looks empty. Rebuild the header from the file size on start-up.
- **File size.** Native capture is 48 kHz stereo 16-bit: about 480 MB per track for the 42-minute meeting on the screens (about 690 MB per hour). The screens show 80.6 MB per track, which is 16 kHz mono. Convert at stop (the `stopping` state); Whisper needs 16 kHz mono anyway.
- Also: long CPU transcription (minutes per meeting), Whisper out of memory on larger models, a missing or invalid API key, no internet at Generate time, recording while another meeting transcribes (CPU contention), and consent (enforced by the API, never bypassed).

## Follow-up decisions after v1.0 (user, 2026-11-28)

- **Claude timeout:** stays at 180 s. The Summary failed screen copy changes to match (built from `details.timeout_s`).
- **Use base model:** a one-off for that meeting. Settings is not changed.
- **Six backend states without a design** (see `docs/architecture.md` / Task 0 report): designed now by `ui-designer`.
- **Copy for the new states:** all 7 of `ui-designer`'s wording choices accepted ("Saving audio" pill, "Transcribe now", badge stays "Transcription failed", etc.). Added to `tala-ui-copy`.
