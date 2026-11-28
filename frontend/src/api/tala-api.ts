import type {
  CurrentRecording,
  Devices,
  MeetingPatch,
  RecordingMeeting,
  RecordingStarted,
  RecordingStopped,
  SoundcheckInfo,
  StartRecordingRequest,
  Status,
  TalaEvent
} from './types'

/**
 * Everything the Record screen needs from the backend. Screens import this interface only.
 * Every method rejects with `ApiError` when the backend answers with an error body, and with a
 * plain `Error` when the backend can't be reached.
 */
export interface TalaApi {
  /** GET /status */
  getStatus(): Promise<Status>
  /** GET /devices: checks the Windows default devices each time. */
  getDevices(): Promise<Devices>
  /** POST /soundcheck: starts the sound check, or extends it. Repeat about every 30 s. */
  startSoundcheck(): Promise<SoundcheckInfo>
  /** DELETE /soundcheck: safe when it isn't running. */
  stopSoundcheck(): Promise<void>
  /** POST /recordings: fails with CONSENT_REQUIRED unless `consent_confirmed` is true. */
  startRecording(request: StartRecordingRequest): Promise<RecordingStarted>
  /** GET /recordings/current: `null` when nothing is recording. */
  getCurrentRecording(): Promise<CurrentRecording | null>
  /** POST /recordings/current/stop */
  stopRecording(): Promise<RecordingStopped>
  /** GET /meetings/{id} (the fields the Record screen uses). */
  getMeeting(id: string): Promise<RecordingMeeting>
  /** PATCH /meetings/{id}: live notes, debounced by the caller. */
  patchMeeting(id: string, patch: MeetingPatch): Promise<RecordingMeeting>
  /** GET /events. Returns the function that stops listening. */
  subscribe(listener: (event: TalaEvent) => void): () => void
}
