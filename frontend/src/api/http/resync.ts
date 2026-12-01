import type { Job } from '../processing-types'
import type { MeetingStatus } from '../meetings-types'
import type { CurrentRecording } from '../types'
import { seg, type Http } from './client'
import type { EventStream } from './events'

/**
 * Events aren't replayed after a reconnect (contract §5), so this reads `GET /recordings/current` and `GET /jobs`
 * and plays what changed as the same events the screens already handle. It watches the meetings that were busy, and
 * for each one the backend no longer lists it reads the meeting and sends `meeting.updated`. Returns the stop function.
 */
export function watchForResync(http: Http, stream: EventStream): () => void {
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
    try {
      const [jobs, current] = await Promise.all([http.json<{ items: Job[] }>('GET', '/jobs'), http.json<CurrentRecording | null>('GET', '/recordings/current')])
      const listed = new Set<string>()
      for (const job of jobs.items) {
        if (job.meeting_id) listed.add(job.meeting_id)
        stream.emit({ type: 'job.progress', data: job })
      }
      if (current) {
        recording = current.meeting_id
        listed.add(current.meeting_id)
      }
      const missed = [...busy, ...(recording && !current ? [recording] : [])].filter((id) => !listed.has(id))
      for (const id of new Set(missed)) {
        const meeting = await http.json<{ status: MeetingStatus; duration_s: number }>('GET', `/meetings/${seg(id)}`)
        if (id === recording) {
          recording = null
          stream.emit({ type: 'recording.stopped', data: { meeting_id: id, duration_s: meeting.duration_s, reason: 'error', job_id: null } })
        }
        busy.delete(id)
        stream.emit({ type: 'meeting.updated', data: { meeting_id: id, status: meeting.status } })
      }
    } catch {
      // Still offline: the next reconnect tries again.
    }
  }

  const offReconnect = stream.onReconnect(() => void resync())
  return () => {
    offEvents()
    offReconnect()
  }
}
