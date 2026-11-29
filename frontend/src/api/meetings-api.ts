import type { ListMeetingsQuery, MeetingListItem, MeetingUpdatedEvent, SummaryJob } from './meetings-types'

/**
 * What the Meetings screen needs from the backend. The real client implements this together with
 * `TalaApi`; screens import the interfaces only. Every method rejects with `ApiError` when the
 * backend answers with an error body, and with a plain `Error` when it can't be reached.
 */
export interface MeetingsApi {
  /** GET /meetings?q=&status=: all matching meetings, newest first (no paging). */
  listMeetings(query?: ListMeetingsQuery): Promise<MeetingListItem[]>
  /** POST /meetings/{id}/summary: Write summary and Retry. Fails with API_KEY_MISSING without a key. */
  requestSummary(id: string): Promise<SummaryJob>
  /** The `meeting.updated` events of GET /events. Returns the function that stops listening. */
  subscribeMeetings(listener: (event: MeetingUpdatedEvent) => void): () => void
}
