# Tala

**Tala** is a small Windows app that takes your meeting notes for you. The name comes from the Tagalog *magtala*, "to take notes", and *tala* also means "star".

It works like Notion's AI Meeting Notes and doesn't send a bot into your meeting:

1. **Records** your microphone and your computer's audio, so it hears everyone in Teams, Zoom or Meet.
2. **Transcribes** both recordings on your own PC with Whisper. The audio never leaves your computer.
3. **Writes the minutes** with the Claude API: summary, decisions, action items, open questions and discussion notes.

Your mic and the computer audio are recorded separately. That's how the transcript tells **you** (`Me`) apart from **everyone else** (`Others`). Claude will use people's names when the conversation makes them clear.

Only the transcript text is sent to Claude. The audio stays on your PC.

---

## Setup (one time)

### 1. Install Python
Install **Python 3.11 or 3.12** from <https://www.python.org/downloads/>. During setup, tick **"Add python.exe to PATH"**.

### 2. Add your Claude API key
1. Go to <https://platform.claude.com>, sign in, and create an API key under **API keys**.
   - On a **Max** plan, you can link the Console organization to your plan to get your monthly API credits: on claude.ai, go to **Settings → Billing → API credits**.
2. Open **Command Prompt** and run this, with your own key:
   ```
   setx ANTHROPIC_API_KEY "sk-ant-..."
   ```
3. Close Command Prompt. The key only works in windows opened after this.

Keep the key private. Don't paste it into the code or share it.

### 3. Install the app
Double-click **`setup.bat`**. It creates a private Python environment in this folder, installs the three packages it needs, and lists your audio devices.

The first transcription downloads the Whisper model, which is about 500 MB for `small`. If your company network blocks huggingface.co, ask IT or download it at home.

---

## Using it

1. Join your meeting.
2. Double-click **`run.bat`**.
3. Type a title. Optionally add attendees and an agenda; these help Claude assign action items.
4. Tell everyone you're recording, tick the consent box, and press **Start recording**. The two bars show sound coming from your mic and from the computer.
5. You can type your own notes in the notes box during the meeting. Claude uses them too.
6. Press **Stop recording**. The app transcribes the audio and writes the minutes, then opens `minutes.md`.

**Transcribe a file...** works on an existing recording, such as an MP3, M4A, WAV or MP4 file. These have no Me/Others split, so every line is labelled `Speaker`.

Each meeting gets its own folder in `Documents\Meeting Notes`:

| File | What it is |
|---|---|
| `minutes.md` | The meeting minutes. Open it in any text editor, or paste it into Word, Confluence, Notion or an email. |
| `transcript.txt` | A timestamped transcript, e.g. `[00:03:12] Others: ...` |
| `mic.wav`, `system.wav` | The raw audio (your mic, and the computer audio) |
| `meeting.json` | Title, date, attendees and your notes |

### Tips
- **Use headphones** if you can. Without them, your mic also hears the other people through your speakers. The app removes most of this echo, but headphones give a cleaner transcript.
- The app records whichever **speakers and mic are your Windows defaults**. If a bar stays empty, check **Settings → System → Sound**, or the device Teams is using.
- **Transcription speed:** on a typical laptop CPU, the `small` model takes very roughly a third to half of the meeting's length. A one-hour meeting takes about 20–30 minutes. An NVIDIA GPU is much faster.

---

## Command-line options

Run these in Command Prompt from this folder:

```
run.bat --file "C:\path\to\call.m4a" --title "Client call"   transcribe + summarize a file
run.bat --process "C:\Users\you\Documents\Meeting Notes\2026-11-27 1400 Weekly sync"   redo everything
run.bat --summarize "C:\Users\you\Documents\Meeting Notes\2026-11-27 1400 Weekly sync" redo only the minutes
run.bat --devices                                                                       list audio devices
```

`--summarize` is useful when the API key wasn't set up yet, or after you change the minutes settings.

---

## Settings (`config.json`)

| Setting | Default | What it does |
|---|---|---|
| `output_folder` | `~/Documents/Meeting Notes` | Where meeting folders go |
| `your_name` | `Me` | Speaker label for your mic. Put your name here. |
| `others_label` | `Others` | Speaker label for the computer audio |
| `whisper_model` | `small` | `base` is faster; `medium` or `large-v3-turbo` are more accurate (best with a GPU) |
| `whisper_device` | `auto` | `auto`, `cpu` or `cuda` |
| `language` | `null` | `null` = detect automatically. Set `"en"` for English, or `"tl"` for Tagalog. For Taglish meetings, try both and see which works better. |
| `claude_model` | `claude-sonnet-5-5` | The Claude model that writes the minutes |
| `minutes_language` | `English` | Language the minutes are written in |
| `remove_echo` | `true` | Drop mic lines that just repeat what came through the speakers |
| `keep_audio` | `true` | Set to `false` to delete the .wav files after the minutes are written |

To change how the minutes are written (sections, length, tone), edit `SYSTEM_PROMPT` in `meeting_recorder.py`.

---

## Before using it at work

- **Get consent** from everyone in the meeting before you record. Recording without it may break company policy or the law.
- **Check with IT and compliance.** Ask them to approve recording, storing the audio on your PC, and sending transcripts to the Claude API. This matters most for meetings that include customer or donor details.
- The minutes come from an automatic transcript, so check names, numbers and owners before you share them.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Run setup.bat first" | Run `setup.bat` and wait until it says *Setup finished*. |
| Computer-audio bar stays empty | Make sure the meeting plays through your Windows default output device. |
| "ANTHROPIC_API_KEY is not set" | Do setup step 2, close and reopen the app, then run `--summarize` on the meeting folder. |
| Model download fails | Your network may block huggingface.co. Try another network once; the model is cached after that. |
| Transcript is slow | Set `whisper_model` to `base`, or use a PC with an NVIDIA GPU. |
| Lines repeated as Me and Others | Wear headphones, or check that `remove_echo` is `true`. |
