import type { SummaryJob } from './meetings-types'
import type {
  AudioPlayback,
  ExportedFile,
  ExportChoice,
  MeetingDetail,
  MeetingEvent,
  MeetingEditPatch,
  MeetingSettings,
  SavedExport,
  Transcript
} from './meeting-types'

/**
 * What the Meeting screen needs from the backend (and, for three of the methods, from Electron). Screens import
 * the interface only. Every method rejects with `ApiError` when the backend answers with an error body, and with a
 * plain `Error` when it can't be reached.
 *
 * `requestSummary` is the only method that can start a summary. The screen calls it from the user's press on
 * Generate summary or Regenerate summary (and Try again), never by itself.
 */
export interface MeetingApi {
  /** GET /meetings/{id} */
  getMeeting(id: string): Promise<MeetingDetail>
  /** GET /meetings/{id}/transcript: `INVALID_STATE` until there is a transcript. */
  getTranscript(id: string): Promise<Transcript>
  /** PATCH /meetings/{id}: Edit details. */
  patchMeeting(id: string, patch: MeetingEditPatch): Promise<MeetingDetail>
  /** DELETE /meetings/{id}: the caller confirms with the user first. */
  deleteMeeting(id: string): Promise<void>
  /** POST /meetings/{id}/summary: Generate, Try again and Regenerate summary. Fails with API_KEY_MISSING without a key. */
  requestSummary(id: string): Promise<SummaryJob>
  /**
   * `md`, `docx` and `txt` are `GET /meetings/{id}/export?format=`; `pdf` is Electron's `printToPDF` of the rendered
   * summary, and is never sent to the backend. Phase 5: the main process does the writing. It fetches the bytes with
   * the token, uses only the basename of the `Content-Disposition` file name as the Save dialog's `defaultPath`, and
   * writes where the user picks. The renderer never supplies a target path. Resolves to the saved file's name, or
   * `null` when the user closed the dialog.
   */
  exportMeeting(id: string, choice: ExportChoice): Promise<ExportedFile | null>
  /** POST /meetings/{id}/export/save: writes summary.docx and summary.txt next to summary.md. */
  saveExportToFolder(id: string): Promise<SavedExport>
  /**
   * Opens the meeting's folder in File Explorer. It takes the meeting id, not a path: in Phase 5 the main process
   * reads `folder_path` itself from `GET /meetings/{id}`, checks it is a directory under the output folder, and only
   * then calls `shell.openPath`. The renderer never hands over a path (on Windows `openPath` also runs files).
   */
  openFolder(meetingId: string): Promise<void>
  /** GET /settings, only `your_name`: the attendee who is the user is shown as "(you)". */
  getSettings(): Promise<MeetingSettings>
  /** The audio player for one meeting. See `AudioPlayback`. */
  openPlayback(id: string, durationS: number): AudioPlayback
  /** The job and meeting events of GET /events. Returns the function that stops listening. */
  subscribe(listener: (event: MeetingEvent) => void): () => void
}
