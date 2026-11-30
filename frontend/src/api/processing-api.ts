import type { Job, ProcessingEvent, ProcessingMeeting, TranscribeJob, TranscribeRequest } from './processing-types'

/**
 * What the Processing screens need from the backend. The real client implements this together with the
 * other API interfaces; screens import the interfaces only. Every method rejects with `ApiError` when the
 * backend answers with an error body, and with a plain `Error` when it can't be reached.
 *
 * There is deliberately no summary method here: Processing never writes a summary. Only the user's press
 * on Generate summary (or Write summary, Retry) does, and that lives on `MeetingsApi`.
 */
export interface ProcessingApi {
  /** GET /meetings/{id} */
  getMeeting(id: string): Promise<ProcessingMeeting>
  /** GET /jobs/{id}: finished jobs stay until the backend restarts. */
  getJob(id: string): Promise<Job>
  /** POST /meetings/{id}/transcribe: Try again, Transcribe now, or Use base model. */
  transcribe(id: string, request?: TranscribeRequest): Promise<TranscribeJob>
  /** DELETE /meetings/{id}: the caller confirms with the user first. */
  deleteMeeting(id: string): Promise<void>
  /** The job and meeting events of GET /events. Returns the function that stops listening. */
  subscribe(listener: (event: ProcessingEvent) => void): () => void
}
