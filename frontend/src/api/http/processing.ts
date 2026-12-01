import type { Job, ProcessingEvent, ProcessingMeeting, TranscribeJob } from '../processing-types'
import type { ProcessingApi } from '../processing-api'
import { seg, type Http } from './client'
import type { EventStream } from './events'
import { pick } from './record'

const JOB_EVENTS: ReadonlySet<string> = new Set(['job.progress', 'job.done', 'job.failed', 'meeting.updated', 'meeting.deleted'])

/** The job and meeting events, shared by Processing and the Meeting screen. */
export const subscribeJobs = (stream: EventStream, listener: (event: ProcessingEvent) => void): (() => void) =>
  stream.subscribe((event) => {
    if (JOB_EVENTS.has(event.type)) listener(event as ProcessingEvent)
  })

export function createProcessingApi(http: Http, stream: EventStream): ProcessingApi {
  return {
    getMeeting: (id) => http.json<ProcessingMeeting>('GET', `/meetings/${seg(id)}`),
    getJob: (id) => http.json<Job>('GET', `/jobs/${seg(id)}`),
    transcribe: (id, request) => http.json<TranscribeJob>('POST', `/meetings/${seg(id)}/transcribe`, request ? pick(request, ['whisper_model']) : {}),
    deleteMeeting: (id) => http.json<void>('DELETE', `/meetings/${seg(id)}`),
    subscribe: (listener) => subscribeJobs(stream, listener)
  }
}
