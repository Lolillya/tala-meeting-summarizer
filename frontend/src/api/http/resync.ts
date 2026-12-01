import type { Job } from '../processing-types'
import type { MeetingStatus } from '../meetings-types'
import { ApiError, type CurrentRecording } from '../types'
import { seg, type Http } from './client'
import type { EventStream } from './events'

/**
 * Events aren't replayed after a reconnect (contract §5), so this reads `GET /recordings/current` and `GET /jobs`
 * and plays what changed as the same events the screens already handle. It re-reads the meetings that were busy and
 * the one on screen (`shown`), and sends `meeting.updated` for each (`meeting.deleted` when it is gone). Returns the stop function.
 */
export function watchForResync(http: Http, stream: EventStream, shown: () => string | null = () => null): () => void {
  const busy = new Set<string>()
  let recording: string | null = null

  const offEvents = stream.subscribe((event) => {
    switch (event.type) {
      case 'recording.started':
        recording = event.data.meeting_id
        break
      case 'recording.stopped':
        if (recording === event.data.meeting_id) recording = null
        break
      case 'job.progress':
        if (event.data.meeting_id && event.data.state !== 'done' && event.data.state !== 'failed') busy.add(event.data.meeting_id)
        break
      case 'job.done':
      case 'job.failed':
      case 'meeting.deleted':
        if (event.data.meeting_id) busy.delete(event.data.meeting_id)
        break
      default:
        break
    }
  })

  const resync = async (): Promise<void> => {
    let jobs: { items: Job[] }
    let current: CurrentRecording | null
    try {
      ;[jobs, current] = await Promise.all([http.json<{ items: Job[] }>('GET', '/jobs'), http.json<CurrentRecording | null>('GET', '/recordings/current')])
    } catch {
      return // Still offline: the next reconnect tries again.
    }
    const listed = new Set<string>()
    for (const job of jobs.items) {
      if (job.meeting_id) listed.add(job.meeting_id)
      stream.emit({ type: 'job.progress', data: job })
    }
    if (current) {
      recording = current.meeting_id
      listed.add(current.meeting_id)
    }
    const open = shown()
    const reread = new Set([...[...busy].filter((id) => !listed.has(id)), ...(recording && !current ? [recording] : []), ...(open ? [open] : [])])
    for (const id of reread) {
      const finished = !listed.has(id) // Still listed means still working: only the screen's own copy needs a refresh.
      try {
        const meeting = await http.json<{ status: MeetingStatus; duration_s: number }>('GET', `/meetings/${seg(id)}`)
        if (finished && id === recording) {
          recording = null
          // The recording ended while offline. `job_id: null` is all that is known here: the meeting's own status tells the rest.
          stream.emit({ type: 'recording.stopped', data: { meeting_id: id, duration_s: meeting.duration_s, reason: 'user', job_id: null } })
        }
        if (finished) busy.delete(id)
        stream.emit({ type: 'meeting.updated', data: { meeting_id: id, status: meeting.status } })
      } catch (error) {
        // Deleted during the gap. Any other failure leaves the id for the next reconnect; the rest still get their turn.
        if (error instanceof ApiError && error.status === 404) {
          busy.delete(id)
          if (recording === id) recording = null
          stream.emit({ type: 'meeting.deleted', data: { meeting_id: id } })
        }
      }
    }
  }

  const offReconnect = stream.onReconnect(() => void resync())
  return () => {
    offEvents()
    offReconnect()
  }
}
