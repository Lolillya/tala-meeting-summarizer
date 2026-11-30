import type { SummaryJob } from './meetings-types'
import type {
  AudioPlayback,
  ExportedFile,
  ExportFormat,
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
   * GET /meetings/{id}/export?format=, then Electron's Save dialog (Phase 5 needs a save-file IPC; PDF is
   * `printToPDF` in Electron). Resolves to the saved file, or `null` when the user closed the dialog.
   */
  exportMeeting(id: string, format: ExportFormat): Promise<ExportedFile | null>
  /** POST /meetings/{id}/export/save: writes summary.docx and summary.txt next to summary.md. */
  saveExportToFolder(id: string): Promise<SavedExport>
  /** Electron `shell.openPath(folder_path)` (Phase 5 needs an open-folder IPC). */
  openFolder(folderPath: string): Promise<void>
  /** GET /settings, only `your_name`: the attendee who is the user is shown as "(you)". */
  getSettings(): Promise<MeetingSettings>
  /** The audio player for one meeting. See `AudioPlayback`. */
  openPlayback(id: string, durationS: number): AudioPlayback
  /** The job and meeting events of GET /events. Returns the function that stops listening. */
  subscribe(listener: (event: MeetingEvent) => void): () => void
}
