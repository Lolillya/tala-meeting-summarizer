/**
 * Types for the Processing screens, copied from docs/api-contract.md v1.1 (sections 2, 3, 4 and 5):
 * `Job`, `TrackInfo`, `MeetingError`, the job errors and the job events.
 */
import type { ErrorBody, Track } from './types'
import type { MeetingStatus } from './meetings-types'

/** Section 3 `TrackInfo.state`. `silent` means the track had no sound and was skipped. */
export type TrackState = 'pending' | 'running' | 'done' | 'failed' | 'silent'

/** Section 3 `TrackInfo`. */
export interface TrackInfo {
  track: Track
  file: string
  device_name: string | null
  /** Size of the 16 kHz mono WAV, `null` while recording or stopping. */
  size_bytes: number | null
  state: TrackState
  /** Transcription progress of this track, 0 to 100. For `failed`, where it stopped. */
  percent: number
  /** Words Whisper heard (before echo removal), once `done`. */
  words: number | null
  talk_s: number | null
}

/** Section 2, "Job errors": the codes the Processing screens know. Others fall back to `message`. */
export type JobErrorCode =
  | 'WHISPER_OUT_OF_MEMORY'
  | 'TRANSCRIPTION_ERROR'
  | 'SILENT_RECORDING'
  | 'NO_SPEECH'
  | 'DISK_FULL'
  | 'RECORDING_INTERRUPTED'
  | 'TRANSCRIPTION_INTERRUPTED'
  | 'MODEL_DOWNLOAD_FAILED'
  | 'NO_INTERNET'
  | 'CLAUDE_TIMEOUT'
  | 'API_KEY_INVALID'
  | 'CLAUDE_API_ERROR'
  | 'SUMMARY_INTERRUPTED'
  | 'INTERNAL_ERROR'

/** Section 3 `MeetingError`: a job error plus when it happened. */
export interface MeetingError extends ErrorBody {
  /** ISO 8601, UTC. */
  at: string
}

export type JobKind = 'transcribe' | 'summary' | 'model_download'
export type JobState = 'queued' | 'running' | 'done' | 'failed'
export type JobStage = 'downloading_model' | 'loading_model' | 'transcribing' | 'merging' | 'writing_summary'

/** Section 3 `Job.tracks`: per-track progress of a transcribe job. */
export interface JobTrack {
  track: Track
  state: TrackState
  percent: number
  words: number | null
}

/** Section 3 `Job`. */
export interface Job {
  id: string
  kind: JobKind
  meeting_id: string | null
  state: JobState
  /** `null` while queued (the screen shows "Waiting"). */
  stage: JobStage | null
  /** 0 to 100 for the whole job, `null` when unknown (a summary job never has one). */
  percent: number | null
  /** `null` for other kinds and while queued. */
  tracks: JobTrack[] | null
  whisper_model: string | null
  message: string | null
  error: ErrorBody | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

/** Section 3 `Meeting`, only the fields the Processing screens read. */
export interface ProcessingMeeting {
  id: string
  title: string
  /** ISO 8601, UTC. */
  started_at: string
  ended_at: string | null
  duration_s: number
  attendees: string
  status: MeetingStatus
  /** Set in `transcription_failed` and `summary_failed`, cleared when the next job starts. */
  error: MeetingError | null
  active_job_id: string | null
  folder_path: string
  tracks: TrackInfo[]
}

/** Section 4, POST /meetings/{id}/transcribe (request). `whisper_model` is a one-off for this meeting. */
export interface TranscribeRequest {
  whisper_model?: 'base'
}

/** Section 4, POST /meetings/{id}/transcribe (202). */
export interface TranscribeJob {
  job_id: string
}

/** Section 5: the live events the Processing screens listen to. */
export type ProcessingEvent =
  | { type: 'job.progress'; data: Job }
  | { type: 'job.done'; data: { job_id: string; kind: JobKind; meeting_id: string | null; status: MeetingStatus | null } }
  | { type: 'job.failed'; data: { job_id: string; kind: JobKind; meeting_id: string | null; error: ErrorBody } }
  | { type: 'meeting.updated'; data: { meeting_id: string; status: MeetingStatus } }
  | { type: 'meeting.deleted'; data: { meeting_id: string } }
