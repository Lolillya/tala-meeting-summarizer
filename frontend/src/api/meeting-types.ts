/**
 * Types for the Meeting screen, copied from docs/api-contract.md v1.1 (sections 3, 4 and 5):
 * `Meeting`, `TranscriptSegment`, the export and save routes.
 */
import type { MeetingError, ProcessingEvent, TrackInfo } from './processing-types'
import type { MeetingStatus } from './meetings-types'
import type { Track } from './types'

/** Section 3 `Meeting.files`: a file that exists in the meeting folder right now. A missing one is simply absent. */
export interface MeetingFile {
  name: string
  size_bytes: number
}

/** Section 3 `Meeting` (full detail). */
export interface MeetingDetail {
  id: string
  title: string
  /** ISO 8601, UTC. */
  started_at: string
  ended_at: string | null
  duration_s: number
  /** Names split on commas and new lines. */
  attendees: string
  attendee_count: number
  notes: string
  consent_confirmed_at: string
  status: MeetingStatus
  error: MeetingError | null
  active_job_id: string | null
  folder_path: string
  tracks: TrackInfo[]
  files: MeetingFile[]
  /** The Whisper model that made the transcript, `null` before there is one. */
  transcript_whisper_model: string | null
  has_summary: boolean
  /** The summary body: starts with `## Overview`, no title or disclaimer header. `null` without a summary. */
  summary_markdown: string | null
  /** The raw model id. Never shown: use `summary_model_label`. */
  summary_model: string | null
  /** "Claude Sonnet 5.5". */
  summary_model_label: string | null
  summary_written_at: string | null
  /** Action rows with Unassigned or Not stated. `0` hides the note, `null` means there is no summary. */
  actions_missing_owner_or_due: number | null
}

/** Section 3 `TranscriptSegment`. */
export interface TranscriptSegment {
  start_s: number
  end_s: number
  speaker: Track
  text: string
}

/** Section 4, GET /meetings/{id}/transcript. */
export interface Transcript {
  segments: TranscriptSegment[]
  whisper_model: string
}

/** Section 4, PATCH /meetings/{id}. An empty title becomes "Meeting". */
export interface MeetingEditPatch {
  title?: string
  attendees?: string
  notes?: string
}

/** Section 4, GET /meetings/{id}/export?format=: the only formats the endpoint has. There is no `pdf`. */
export type ExportFormat = 'md' | 'docx' | 'txt'

/** What the Export menu offers: the backend formats, and PDF, which Electron makes with `printToPDF`. Never sent as `?format=pdf`. */
export type ExportChoice = ExportFormat | 'pdf'

/** The file the user saved. */
export interface ExportedFile {
  file_name: string
}

/** Section 4, POST /meetings/{id}/export/save (200). */
export interface SavedExport {
  folder_path: string
  files: MeetingFile[]
}

/**
 * Section 3 `Settings`, only what the Meeting screen reads: which attendee is the user, and the model Generate
 * summary will use. `claude_model_label` is not a `Settings` field: the client reads it from `GET /settings/options`
 * (`claude_models`, the entry whose `id` is `claude_model`), so the screen never shows the raw id.
 */
export interface MeetingSettings {
  your_name: string
  claude_model: string
  claude_model_label: string
}

/** The live events the Meeting screen listens to (the same stream as Processing). */
export type MeetingEvent = ProcessingEvent

export interface PlaybackState {
  position_s: number
  playing: boolean
  /** 1 is normal speed. */
  rate: number
}

/**
 * The Audio tab's seam. Phase 4 has no audio file, so the fake plays a clock. Phase 5 implements this over
 * `<audio>` elements for `GET /meetings/{id}/audio/{me|others}?token=` (the one route that accepts the token in
 * the query), keeping both tracks in step. The screen only talks to this interface.
 */
export interface AudioPlayback {
  readonly duration_s: number
  getState(): PlaybackState
  play(): void
  pause(): void
  seek(seconds: number): void
  setRate(rate: number): void
  /** Called on every change of position, play state or rate. Returns the function that stops listening. */
  subscribe(listener: (state: PlaybackState) => void): () => void
  /**
   * Pauses and lets go of the audio files, so Windows can delete them. The screen calls it before Delete. Playing
   * again after a failed delete takes the audio up again from the same position.
   */
  release(): void
  /** Stops for good. The screen calls it on leaving. */
  dispose(): void
}
