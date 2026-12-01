import type { MeetingsApi } from '../meetings-api'
import type { ListMeetingsQuery, MeetingListItem, SummaryJob } from '../meetings-types'
import { seg, type Http } from './client'
import type { EventStream } from './events'

/** GET /meetings?q=&status= */
export const listPath = (query?: ListMeetingsQuery): string => {
  const params = new URLSearchParams()
  if (query?.q) params.set('q', query.q)
  if (query?.status) params.set('status', query.status)
  const text = params.toString()
  return text ? `/meetings?${text}` : '/meetings'
}

export function createMeetingsApi(http: Http, stream: EventStream): MeetingsApi {
  return {
    listMeetings: async (query) => (await http.json<{ items: MeetingListItem[] }>('GET', listPath(query))).items,
    // Only a press on Write summary or Retry gets here (the screen's own guard); nothing else calls it.
    requestSummary: (id) => http.json<SummaryJob>('POST', `/meetings/${seg(id)}/summary`, {}),
    subscribeMeetings: (listener) => {
      const off = stream.subscribe((event) => {
        if (event.type === 'meeting.updated') listener(event)
      })
      // After a reconnect the list may be stale. The screen refetches on any event and matches rows by id, so an empty id changes no row.
      const offReconnect = stream.onReconnect(() => listener({ type: 'meeting.updated', data: { meeting_id: '', status: 'done' } }))
      return () => {
        off()
        offReconnect()
      }
    }
  }
}
