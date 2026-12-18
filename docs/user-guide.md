# Tala user guide

Tala records your meetings on your own Windows PC. It writes a transcript on this PC, and it can write a summary with Claude when you ask it to.

## What Tala does

- Tala records two tracks. **Me** is your microphone. **Others** is the sound from your computer, such as a Teams, Zoom or Meet call.
- Tala writes the transcript on this PC, with Whisper.
- Tala writes a summary with Claude, only when you press **Generate summary**.

## Privacy: what stays on your PC

- **Audio stays on this PC.** Tala never uploads your recordings.
- **Only the transcript text goes to Claude.** That happens only when you press **Generate summary**. Tala never sends anything on its own.
- **Everyone must be told before recording.** Tala won't start a recording until you confirm that everyone in the meeting knows.

## Install Tala

Tala installs for your Windows account only. The installer doesn't ask for an administrator password.

1. Open the Tala releases page: `https://github.com/Lolillya/tala-meeting-summarizer/releases`.
2. Under the newest release, download **Tala.Setup.0.1.0.exe**. It is about 204 MB.
3. Close Tala if it is open.
4. Open the file you downloaded. The installer runs without questions. Tala opens when the install finishes.
5. If Windows shows **Windows protected your PC**, press **More info**, then press **Run anyway**. Windows shows this because this version of Tala is not signed with a paid certificate. It is expected for version 0.1.0.

Tala takes about 650 MB on your PC once installed. You'll find it in the Start menu as **Tala**.

Tala doesn't update itself. To get a new version, come back to the releases page and install the new **Tala.Setup** file the same way. Close Tala before you run it.

To remove Tala, see [Uninstall Tala](#uninstall-tala).

## Before you start

You need:

- Windows 10 or Windows 11, 64-bit.
- A Claude API key, if you want summaries. Tala reads the key from the `ANTHROPIC_API_KEY` environment variable. You can still record and transcribe without one.
- Claude API usage is billed separately by Anthropic. A Claude Pro or Max subscription doesn't cover it. A summary costs a few cents.
- An internet connection the first time Tala downloads the Whisper speech model (about 0.5 GB for the default **small** model). After that, transcription works offline.
- Tala transcribes on your PC's processor (CPU) in this version. It doesn't use a graphics card yet, so transcripts can take a while on an older PC.

### Add your Claude API key

1. Press the Windows **Start** button and search for "environment variables".
2. Choose **Edit environment variables for your account**.
3. Under **User variables**, press **New**.
4. For **Variable name**, type `ANTHROPIC_API_KEY`.
5. For **Variable value**, paste your key.
6. Press **OK**, then close and open Tala again.

Tala never shows your key, and it never saves it to a file.

### Allow microphone access

Tala needs Windows to let it use your microphone.

1. Open **Settings**, then **Privacy & security**, then **Microphone**.
2. Turn on **Microphone access**.
3. Turn on **Let desktop apps access your microphone**.
4. Go back to Tala and press **Try again**.

If Tala says **Windows is blocking your microphone**, press **Open settings** in Tala to go to this page.

### Choose your microphone and speakers

Tala uses the microphone and speakers that Windows uses by default.

1. To change them, open Windows **Settings**, then **System**, then **Sound**.
2. Choose your microphone under **Input** and your speakers or headset under **Output**.
3. Open Tala and check the **Sound check** on the **New recording** screen. **Your mic** and **Computer audio** should both show their device names and move when you speak or play sound.

A headset works best. With laptop speakers, your colleagues' voices can reach your microphone and appear twice in the transcript.

## First run

The first time you open Tala, it takes you through three steps.

1. **Welcome to Tala.** Press **Get started**.
2. **About you.** Type your name in **Your name**. Your mic is labelled **Me** in transcripts, and summaries use this name for your action items. Check **Save meetings to**. To use another folder, type its full path there, such as `C:\Users\you\Documents\Meeting Notes`. Press **Change** to move the cursor into that box. Press **Continue**. Press **Back** to go back a step.
3. **Check setup.** Tala checks four things: **Transcription**, **Microphone**, **Computer audio** and **Summary**. A problem here is a warning. It doesn't stop you. Press **Finish setup** when you're done.

The **Transcription** check downloads the Whisper model the first time. Tala says **Downloading Whisper** with a percentage. You can press **Finish setup** while it downloads. Tala transcribes after the download finishes.

## Record a meeting

Before every meeting, tell everyone that you will record it.

1. In the sidebar, press **New recording**.
2. Type a **Title** for the meeting. You can also add **Attendees** and **Agenda and notes**.
3. Check the **Sound check**.
4. Tick **I've told everyone in the meeting that it's being recorded**. Tala confirms with **Consent confirmed at** and the time.
5. Press **Start recording**.

Tala shows **Recording** in red, with a timer. The two level bars show your mic and the computer audio as they move.

You must tick the consent box for every meeting. Until you do, the **Start recording** button is off, and Tala says **Tick the consent box to start**.

If Tala can't hear your computer audio, it says **Tala can't hear your computer audio**. Turn on your speakers or headset, then press **Try again**. Without it, the sound from Others won't appear in the transcript.

## Stop a recording

1. Press **Stop recording**.
2. Tala shows **Saving audio** while it saves both tracks to this PC.
3. Tala then transcribes the recording. The **Processing** screen shows each step: **Audio saved**, **Your mic transcribed**, **Transcribing computer audio** and **Writing summary**. The status shows the progress, for example **Transcribing 45%**.
4. When the transcript is ready, the meeting shows **Transcript ready**.

**Transcript ready** means Tala is waiting for you. Nothing has been sent to Claude yet.

To start another recording, press **New recording**.

## If transcription fails

The meeting shows **Transcription failed**. Your audio is kept.

| What you see | What to do |
|---|---|
| **Transcription failed**, with a plain reason | Press **Try again**. Tala only does the part that didn't finish. |
| Memory is low | Press **Use base model**. It uses about half the memory. Your Whisper model setting doesn't change. |
| The recording was interrupted | Press **Transcribe now**. This is available when Tala or the PC stopped during a recording. |
| The transcription was interrupted | Press **Try again**. |

## Generate a summary

1. In the sidebar, press **Meetings**, then open the meeting.
2. Check the **Transcript** tab if you want to read it first.
3. Press **Generate summary**.
4. Tala shows **Writing summary** while Claude writes it. Tala sends only the transcript text.
5. When the summary is ready, the meeting shows **Done**.

A summary starts with **Overview**. Under it you'll find key decisions, action items and open questions, with timed notes from the discussion.

- Owners and dates that nobody mentioned show as **Unassigned** or **Not stated**. Tala left them blank instead of guessing.
- To write the summary again, press **Regenerate summary**. If the new summary fails, Tala keeps the earlier one.

If Claude doesn't answer within 3 minutes, Tala shows **Tala couldn't write the summary** and says that Claude didn't answer within 3 minutes. Your audio and transcript are saved. Press **Try again** when you're ready.

The summary shows **Claude Sonnet 5.5** as the model that wrote it.

## Copy, export and open the folder

On a meeting, you can:

- Press **Copy summary** or **Copy transcript** to copy the text.
- Press **Export** to save a file somewhere else on your PC (see below).
- Press **Save to the meeting folder** in the **Export** menu to keep a Word and a text copy of the summary with the meeting.
- Press **Open folder** to open the meeting's folder (see below).

### Export a file

1. Open the meeting and press **Export**.
2. Choose one format:
   - **Markdown (.md)**, for Notion, Obsidian or GitHub.
   - **Word document (.docx)**, which opens in Word or Google Docs.
   - **PDF**, to share as it is.
   - **Plain text (.txt)**, with no formatting.
3. In the Windows window that opens, choose where to save the file, then save it. Press **Cancel** in that window to save nothing.

Markdown, Word, PDF and **Save to the meeting folder** need a summary. Plain text needs a transcript. An item that isn't ready is greyed out and says **Needs a summary**.

The PDF shows the summary as it looks on screen. It always uses light colours. It has no sidebar, tabs or buttons. Its file name starts with the meeting's date and time, like the other exports.

### Open the meeting folder

1. Press **Open folder** in the **Files** section of the side panel, or press the **More actions** button and choose **Open folder**.
2. Tala opens the folder in File Explorer. Tala finds the folder itself, so you don't need to look for it.

The **Files** section appears once a meeting has a summary, or its summary has failed.

If the folder was moved or deleted, Tala says **Tala can't find this meeting's folder. It may have been moved or deleted.** If Windows can't open it, Tala says **Tala couldn't open the folder. Open it from File Explorer instead.**

Each meeting's files are in a folder named with its date, time and title, under your **Save meetings to** folder. The folder holds `mic.wav`, `computer.wav`, `transcript.txt` and `summary.md`. After **Save to the meeting folder**, it also holds `summary.docx` and `summary.txt`.

## Notifications

When a transcript or summary is ready and Tala is in the background, Windows shows a notification:

| Notification | Text |
|---|---|
| **Transcript ready** | Tala finished the transcript for "Weekly product sync". Generate the summary when you want it. |
| **Summary ready** | Tala finished the summary for "Weekly product sync". |

- The notification shows the meeting title only. It never shows transcript text.
- Click the notification to open that meeting.
- Tala shows no notification while its window is in front.
- A notification never writes a summary. Press **Generate summary** for that.
- If you don't see notifications, check that Windows allows them for Tala: **Settings**, then **System**, then **Notifications**.

## Meetings

Press **Meetings** in the sidebar to see your meetings. Each row shows the title, date, length, number of people and status.

- Type in the search box to find a meeting. Search covers titles, notes, summaries and transcripts.
- A row with **Transcript ready** has a **Write summary** button. A row with **Summary failed** has a **Retry** button. Both write the summary only when you press them.
- Open a meeting to read its summary, transcript or audio. Use the **Audio** tab to play the recording.
- Press the **More actions** button for **Open folder**, **Edit details** and **Delete meeting**.

**Edit details** changes the title, attendees and notes. The summary stays as it is. Press **Regenerate summary** to update it.

**Delete meeting** removes the meeting's audio, transcript and summary from this PC. Tala asks you to confirm first. Press **Cancel** to keep the meeting. Files you added to the meeting folder stay. The meeting can't be brought back after you delete it.

When you have no meetings yet, the screen says **No meetings yet**. Press **New recording** to record your first one.

## Settings

Press **Settings** at the bottom of the sidebar. Tala saves each change as soon as you make it.

| Setting | What it does |
|---|---|
| **Your name** | Your name in summaries, from 1 to 60 characters. Your mic is labelled **Me** in transcripts. |
| **Theme** (**Light**, **Dark**, **Match Windows**) | Changes how Tala looks. **Match Windows** follows your Windows colour setting. |
| **Whisper model** | The speech model for transcripts. **small** is recommended. Larger models are more accurate but slower. |
| **Language** | **Detect automatically** works for most meetings. You can pick one language instead. |
| **Claude model** | The Claude model that writes summaries. It shows as **Claude Sonnet 5.5**. |
| **API key** | Shows **Found** when Tala can read your key. Otherwise it asks you to add the key (see **Add your Claude API key** above). |
| **Folder** | Where Tala saves meetings. Press **Change** to pick a folder. |

### Choose the folder for meetings

Tala needs a full folder path on a drive, such as `C:\Users\you\Documents`. Press **Change** to open the Windows folder picker and choose one, or type the path in the box.

| Works | Not allowed |
|---|---|
| `C:\Users\you\Documents\Meeting Notes` | `\\server\share\Notes` (a network folder) |
| `D:\Meetings` (the folder must already exist) | `\\?\C:\Notes` (a device path) |
| `Z:\Meetings` (a mapped network drive, see the note below) | `C:Notes` (no slash after the drive letter) |

If you type a folder that isn't allowed, Tala says **Tala needs a full folder path, like C:\Users\you\Documents.** and keeps the old folder.

**Mapped network drive:** you can save meetings to a network drive that you have mapped to a drive letter, such as `Z:`. A saved recording can fail if the network connection drops while Tala is saving to that drive. Keep the connection up while you record. If you want the safest option, save to a folder on this PC.

- Tala creates the default folder for you. Any other folder you choose must already exist. In the folder picker, you can make a new folder.
- A folder you pick is saved like a typed one, and Tala checks it the same way.
- A new folder applies to new meetings only. Older meetings stay in their own folders.
- If an older network folder is saved, Tala uses the default folder instead.

## Quit Tala

Closing the Tala window, or quitting Tala, shuts it down. Your meetings are kept.

- If you are not recording, Tala closes.
- If you are recording, Tala asks **Tala is recording**. Choose one of two buttons:
  - **Stop and quit** saves the audio from the meeting on this PC, then closes Tala.
  - **Keep recording** goes back to the recording and leaves Tala open.

Only one Tala runs at a time. If you open Tala again while it is open, the window you already have comes to the front.

If Tala or the PC stops during a recording, the audio that was saved is kept. The next time you open Tala, the meeting shows **Transcription failed** and you can press **Transcribe now**.

## When Tala isn't ready

When you open Tala, you see **Tala is starting…**, a progress bar and the words **This can take up to a minute the first time.** Tala's background service starts during that time. This is the part that records and transcribes.

If the service doesn't start, Tala shows **Tala isn't ready**, with the reason, and the words **Your meetings on this PC are safe.** Then:

1. Press **Try again**.
2. If it still fails, press **Quit**, open Tala again, and press **Try again** if the screen comes back.
3. If it still fails, restart your PC and open Tala.

| Reason you might see | What it means |
|---|---|
| **Tala didn't start within a minute.** | The service was slow to start. Press **Try again**. |
| **Tala can't start because its settings are not valid.** | Quit Tala and open it again. |
| **Tala stopped unexpectedly.** | The service stopped while Tala was open. Press **Try again**. |
| **Tala can't find its background service.** | Reinstall Tala, then open it again. |
| **Tala couldn't start its background service.** | Quit Tala and open it again, or restart this PC. |

Your meetings are not lost. The audio, transcripts and summaries stay on this PC.

If you ask for help, the log file may help. It is at `%LOCALAPPDATA%\Tala\logs\tala.log`. The log never contains your API key, your transcript text or your recordings.

## Where Tala keeps your files

| What | Where |
|---|---|
| The Tala program | `%LOCALAPPDATA%\Programs\tala` |
| Meetings: audio, transcript and summary | `Documents\Meeting Notes`, or the folder you chose in **Settings** |
| Meeting list and settings | `%LOCALAPPDATA%\Tala` (`tala.db` and `settings.json`) |
| Speech models | `%LOCALAPPDATA%\Tala\models` |
| Log file | `%LOCALAPPDATA%\Tala\logs\tala.log` |
| Electron's own files | `%APPDATA%\Tala` |

To open one of these folders, paste its path into the address bar of File Explorer. For example, type `%LOCALAPPDATA%\Tala` and press **Enter**.

## Uninstall Tala

1. Close Tala.
2. Open **Settings**, then **Apps**. On Windows 11, choose **Installed apps**. On Windows 10, choose **Apps & features**.
3. Find **Tala** in the list. Choose **Uninstall**, then confirm.

Uninstalling removes the Tala program and its Start-menu shortcut. **It never deletes your meetings or your settings.** These stay on your PC:

- `Documents\Meeting Notes`, or the folder you chose for meetings. This holds your recordings, transcripts and summaries.
- `%LOCALAPPDATA%\Tala`. This holds the meeting list, your settings, the speech models and the log file.
- `%APPDATA%\Tala`. This holds Electron's own files.

When you install Tala again, your old meetings and settings are still there.

To delete your data as well, delete those folders by hand after you uninstall. Deleting `Documents\Meeting Notes` removes your recordings for good. Only do this if you are sure you don't need them.
