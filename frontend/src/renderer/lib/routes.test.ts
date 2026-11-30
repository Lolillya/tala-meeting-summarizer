import type { MeetingListItem, MeetingStatus } from '@api'
import { routeForRow } from './routes'

const row = (status: MeetingStatus): MeetingListItem => ({ id: 'mtg_1', title: 'T', started_at: '2026-11-28T10:00:00Z', duration_s: 60, attendee_count: 1, status, has_summary: false })

describe('routeForRow', () => {
  it('does nothing for a meeting still recording or saving its audio', () => {
    expect(routeForRow(row('recording'))).toBeNull()
    expect(routeForRow(row('stopping'))).toBeNull()
  })

  it('opens Processing while Tala works or after a failed transcription', () => {
    for (const s of ['transcribing', 'writing_summary', 'transcription_failed'] as const) {
      expect(routeForRow(row(s))).toEqual({ name: 'processing', id: 'mtg_1', diskFull: false })
    }
  })

  it('opens the meeting for everything else', () => {
    for (const s of ['transcript_ready', 'summary_failed', 'done'] as const) {
      expect(routeForRow(row(s))).toEqual({ name: 'meeting', id: 'mtg_1' })
    }
  })

  it('remembers a disk-full stop, so the alert shows when the row is opened later', () => {
    expect(routeForRow(row('transcribing'), new Set(['mtg_1']))).toEqual({ name: 'processing', id: 'mtg_1', diskFull: true })
    expect(routeForRow(row('transcribing'), new Set(['mtg_other']))).toEqual({ name: 'processing', id: 'mtg_1', diskFull: false })
  })
})
