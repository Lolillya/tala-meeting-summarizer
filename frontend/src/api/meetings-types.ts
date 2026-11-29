/**
 * Types for the Meetings screen, copied from docs/api-contract.md (sections 3, 4 and 5).
 * Kept apart from types.ts, which the Record screen uses.
 */

/** Section 3: where a meeting is in its life. */
export type MeetingStatus =
  | 'recording'
  | 'stopping'
  | 'transcribing'
  | 'transcription_failed'
  | 'transcript_ready'
  | 'writing_summary'
  | 'summary_failed'
  | 'done'

/** Section 3 `MeetingListItem`. */
export interface MeetingListItem {
  id: string
  title: string
  /** ISO 8601, UTC. */
  started_at: string
  duration_s: number
  attendee_count: number
  status: MeetingStatus
  has_summary: boolean
}

/** Section 4, GET /meetings: `q` is plain words, `status` filters by one status. */
export interface ListMeetingsQuery {
  q?: string
  status?: MeetingStatus
}

/** Section 4, POST /meetings/{id}/summary (202). */
export interface SummaryJob {
  job_id: string
}

/** Section 5: the only live event the Meetings screen listens to. Refetch what you show. */
export interface MeetingUpdatedEvent {
  type: 'meeting.updated'
  data: { meeting_id: string; status: MeetingStatus }
}
