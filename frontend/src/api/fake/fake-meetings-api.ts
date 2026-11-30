import type { MeetingsApi } from '../meetings-api'
import type { MeetingsScenario } from '../meetings-scenarios'
import type { ListMeetingsQuery, MeetingListItem, MeetingStatus, MeetingUpdatedEvent } from '../meetings-types'
import { ApiError } from '../types'

const SUMMARY_MS = 3000
const BUSY: ReadonlySet<MeetingStatus> = new Set(['recording', 'stopping', 'transcribing', 'writing_summary'])
const MIN = 60

interface Seed extends MeetingListItem {
  /** Words the search also finds (notes, attendees, summary, transcript). Never shown. */
  searchText: string
}

/** A local date and time: `daysAgo` days before `now`, at "HH:MM". Returned as ISO 8601 in UTC. */
function at(now: Date, daysAgo: number, time: string): string {
  const [h, m] = time.split(':').map(Number)
  const d = new Date(now)
  d.setDate(d.getDate() - daysAgo)
  d.setHours(h, m, 0, 0)
  return d.toISOString()
}

let counter = 0
function seed(now: Date, daysAgo: number, time: string, title: string, minutes: number, people: number, status: MeetingStatus, searchText = ''): Seed {
  counter += 1
  return {
    id: `mtg_${counter.toString(16).padStart(32, '0')}`,
    title,
    started_at: at(now, daysAgo, time),
    duration_s: minutes * MIN,
    attendee_count: people,
    status,
    has_summary: status === 'done',
    searchText
  }
}

/** The eight meetings of the design (8 meetings, 5 h 35 min). */
function designMeetings(now: Date): Seed[] {
  return [
    seed(now, 0, '15:30', 'Budget check-in', 22, 3, 'writing_summary', 'Q4 spend travel budget tools renewal Figma Zoom'),
    seed(now, 0, '13:00', 'Hiring sync: QA lead', 31, 4, 'transcript_ready', 'candidates interview loop offer'),
    seed(now, 0, '09:00', '1:1 with Priya', 28, 2, 'done', 'career growth feedback'),
    seed(now, 1, '16:00', 'Vendor call: Kestrel Audio', 35, 3, 'summary_failed', 'pricing contract renewal'),
    seed(now, 2, '15:00', 'Customer interview: Halvorsen', 47, 3, 'done', 'onboarding pain points export'),
    seed(now, 2, '10:00', 'Sprint planning', 72, 8, 'done', 'capacity estimates import bug'),
    seed(now, 3, '10:00', 'Weekly product sync', 42, 6, 'done', 'release scope consent wording export import bug'),
    seed(now, 4, '14:30', 'Design review: onboarding', 58, 4, 'done', 'first run checklist copy')
  ]
}

const LONG_TITLES = [
  'Quarterly planning for the platform migration, including budget, staffing and the vendor shortlist for the second half of the year',
  'Retrospective: the November release, what went well, what slipped, and what we change before the December freeze',
  'Supercalifragilisticexpialidocious_integration_review_with_a_title_that_has_no_spaces_at_all_to_test_truncation'
]
const TOPICS = ['Roadmap review', 'Support escalations', 'Security training', 'Onboarding call', 'Finance sync', 'Partner demo', 'Standup', 'Offsite planning']
const STATUSES: MeetingStatus[] = ['done', 'done', 'done', 'transcript_ready', 'summary_failed', 'done', 'transcription_failed', 'done', 'writing_summary', 'done']

/** Every status the list shows, long titles, and 60+ rows, so scrolling and truncation can be tested. */
function manyMeetings(now: Date): Seed[] {
  const rows = designMeetings(now)
  rows.unshift(
    seed(now, 0, '16:10', 'Live: partner demo', 0, 5, 'recording'),
    seed(now, 0, '15:50', 'Standup', 0, 4, 'stopping'),
    seed(now, 0, '14:20', 'Support escalation review', 18, 3, 'transcribing', 'refund backlog'),
    seed(now, 1, '11:00', 'Interview: ops analyst', 9, 2, 'transcription_failed')
  )
  LONG_TITLES.forEach((title, i) => rows.push(seed(now, 5 + i, '09:30', title, 95 + i * 20, 12 + i, i === 0 ? 'transcript_ready' : 'done')))
  for (let i = 0; i < 48; i++) {
    rows.push(seed(now, 6 + Math.floor(i / 2), i % 2 ? '14:00' : '10:30', `${TOPICS[i % TOPICS.length]} ${i + 1}`, 15 + ((i * 7) % 70), 1 + (i % 9), STATUSES[i % STATUSES.length]))
  }
  return rows
}

function seedsFor(scenario: MeetingsScenario, now: Date): Seed[] {
  switch (scenario) {
    case 'meetings-empty':
    case 'meetings-offline':
      return []
    case 'meetings-many':
      return manyMeetings(now)
    default:
      return designMeetings(now)
  }
}

/** Contract rule: each word must match, and the last one as a prefix. Case does not matter. */
function matches(seedRow: Seed, q: string): boolean {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const tokens = `${seedRow.title} ${seedRow.searchText}`.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean)
  return words.every((word, i) => (i === words.length - 1 ? tokens.some((t) => t.startsWith(word)) : tokens.includes(word)))
}

/** `remove` is how a delete made on another screen reaches the list. */
export type FakeMeetingsApi = MeetingsApi & {
  dispose: () => void
  remove: (id: string) => void
  /** Edit details made on the Meeting screen. */
  update: (id: string, patch: { title?: string; attendee_count?: number }) => void
}

/** An in-memory MeetingsApi. `now` only fixes the seed dates, so tests are steady. */
export function createFakeMeetingsApi(scenario: MeetingsScenario, now: Date = new Date()): FakeMeetingsApi {
  const rows = new Map(seedsFor(scenario, now).map((r) => [r.id, r]))
  const listeners = new Set<(event: MeetingUpdatedEvent) => void>()
  const timers = new Set<ReturnType<typeof setTimeout>>()

  const emit = (id: string, status: MeetingStatus): void =>
    listeners.forEach((l) => l({ type: 'meeting.updated', data: { meeting_id: id, status } }))

  return {
    async listMeetings(query: ListMeetingsQuery = {}): Promise<MeetingListItem[]> {
      // A backend that isn't running looks like a failed network call, not an error body.
      if (scenario === 'meetings-offline') throw new TypeError('Failed to fetch')
      return [...rows.values()]
        .filter((r) => (query.status ? r.status === query.status : true) && matches(r, query.q ?? ''))
        .sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at))
        .map(({ searchText: _searchText, ...item }) => {
          void _searchText
          return item
        })
    },

    async requestSummary(id: string) {
      const row = rows.get(id)
      if (!row) throw new ApiError(404, { code: 'NOT_FOUND', message: "Tala can't find that meeting.", details: {} })
      // Contract §4 (Summary), in this order: NOT_FOUND, MEETING_BUSY, INVALID_STATE.
      if (BUSY.has(row.status)) {
        throw new ApiError(409, { code: 'MEETING_BUSY', message: 'Tala is still working on this meeting. Wait for it to finish.', details: { status: row.status } })
      }
      if (row.status === 'transcription_failed') {
        throw new ApiError(409, { code: 'INVALID_STATE', message: 'This meeting has no transcript yet.', details: { status: row.status } })
      }
      rows.set(id, { ...row, status: 'writing_summary' })
      emit(id, 'writing_summary')
      const timer = setTimeout(() => {
        timers.delete(timer)
        rows.set(id, { ...row, status: 'done', has_summary: true })
        emit(id, 'done')
      }, SUMMARY_MS)
      timers.add(timer)
      return { job_id: `job_${'0'.repeat(31)}2` }
    },

    remove(id: string) {
      rows.delete(id)
    },

    update(id, patch) {
      const row = rows.get(id)
      if (!row) return
      rows.set(id, { ...row, ...(patch.title !== undefined ? { title: patch.title } : {}), ...(patch.attendee_count !== undefined ? { attendee_count: patch.attendee_count } : {}) })
    },

    subscribeMeetings(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },

    dispose() {
      timers.forEach(clearTimeout)
      timers.clear()
      listeners.clear()
    }
  }
}
