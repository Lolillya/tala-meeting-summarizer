/**
 * Types for what the Record screen uses, copied from docs/api-contract.md v1.1 (sections 2, 3, 4, 5).
 * A real HTTP client replaces the fake in Phase 5; the types stay as they are.
 */

/** Section 3: the two tracks. "me" is the microphone, "others" is computer audio. */
export type Track = 'me' | 'others'

/** Section 2: the body of every failed request. On the wire it is wrapped as `{ "error": { … } }`. */
export interface ErrorBody {
  code: string
  message: string
  details: Record<string, unknown>
}

/** Section 2: warnings are not errors. The request succeeds. */
export type WarningCode = 'NO_COMPUTER_AUDIO' | 'NO_MICROPHONE' | 'MIC_SILENT'
export interface ApiWarning {
  code: WarningCode
  message: string
}

/** Section 2: the request errors the Record screen can get. */
export type RecordErrorCode =
  | 'UNAUTHORIZED'
  | 'VALIDATION_ERROR'
  | 'NOT_FOUND'
  | 'CONSENT_REQUIRED'
  | 'ALREADY_RECORDING'
  | 'NOT_RECORDING'
  | 'MICROPHONE_BLOCKED'
  | 'NO_AUDIO_DEVICE'
  | 'DISK_FULL'
  | 'OUTPUT_FOLDER_UNAVAILABLE'
  | 'INTERNAL_ERROR'

/** Thrown by every TalaApi method when the backend answers with an error body. */
export class ApiError extends Error {
  readonly code: RecordErrorCode | string
  readonly status: number
  readonly details: Record<string, unknown>

  constructor(status: number, body: ErrorBody) {
    super(body.message)
    this.name = 'ApiError'
    this.status = status
    this.code = body.code
    this.details = body.details
  }
}

/** Section 4, GET /status. */
export interface Status {
  api_key_set: boolean
  whisper_model: string
  whisper_model_ready: boolean
  recording: boolean
  soundcheck: boolean
}

/** Section 4, GET /devices. `blocked` is only for the microphone. */
export type DeviceState = 'ok' | 'not_found' | 'blocked'
export interface DeviceInfo {
  state: DeviceState
  name: string | null
}
export interface Devices {
  microphone: DeviceInfo
  computer_audio: DeviceInfo
}

/** Section 4, POST /soundcheck. */
export interface SoundcheckInfo {
  devices: Devices
  expires_at: string
  timeout_s: number
}

/** Section 4, POST /recordings (request). */
export interface StartRecordingRequest {
  title: string
  attendees: string
  notes: string
  consent_confirmed: boolean
}

/** Section 4, POST /recordings (201). */
export interface RecordingStarted {
  meeting_id: string
  started_at: string
  consent_confirmed_at: string
  tracks: Track[]
  warnings: ApiWarning[]
}

/** Section 4, GET /recordings/current. `null` when nothing is recording. */
export interface CurrentRecording {
  meeting_id: string
  state: 'recording' | 'stopping'
  started_at: string
  elapsed_s: number
  tracks: Track[]
  warnings: ApiWarning[]
}

/** Section 4, POST /recordings/current/stop (202). */
export interface RecordingStopped {
  meeting_id: string
  duration_s: number
}

/**
 * Section 3 `Meeting`, only the fields the Record screen reads or writes.
 * Used for GET and PATCH /meetings/{id} (live notes, and the header after a reconnect).
 */
export interface RecordingMeeting {
  id: string
  title: string
  attendees: string
  notes: string
  started_at: string
  consent_confirmed_at: string
}
export type MeetingPatch = Partial<Pick<RecordingMeeting, 'title' | 'attendees' | 'notes'>>

/** Section 5: the live events the Record screen listens to. */
export type TalaEvent =
  | { type: 'audio.levels'; data: { source: 'recording' | 'soundcheck'; me: number | null; others: number | null } }
  | { type: 'soundcheck.stopped'; data: { reason: 'timeout' | 'request' | 'recording_started' | 'error' } }
  | { type: 'recording.started'; data: { meeting_id: string; started_at: string; tracks: Track[]; warnings: ApiWarning[] } }
  | { type: 'recording.warning'; data: { meeting_id: string; warning: ApiWarning } }
  | { type: 'recording.stopping'; data: { meeting_id: string; reason: 'user' | 'disk_full' | 'shutdown' | 'error' } }
  | {
      type: 'recording.stopped'
      data: { meeting_id: string; duration_s: number; reason: 'user' | 'disk_full' | 'shutdown' | 'error'; job_id: string | null }
    }
