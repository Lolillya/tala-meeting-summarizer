import '@testing-library/jest-dom/vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { MeetingListItem, MeetingsApi } from '@api'
import { MeetingsScreen } from './meetings-screen'

const retryRow: MeetingListItem = {
  id: 'mtg_1',
  title: 'Vendor call',
  started_at: '2026-11-27T10:00:00Z',
  duration_s: 1320,
  attendee_count: 3,
  status: 'summary_failed',
  has_summary: false
}

describe('Retry that fails fast', () => {
  it('goes back to Retry once the next fetch says the meeting is still failed', async () => {
    // The backend accepts the request, the job fails before the list is read again, so the status never changed.
    const api = {
      listMeetings: vi.fn<MeetingsApi['listMeetings']>(async () => [retryRow]),
      requestSummary: vi.fn<MeetingsApi['requestSummary']>(async () => ({ job_id: 'job_1' })),
      subscribeMeetings: vi.fn<MeetingsApi['subscribeMeetings']>(() => () => undefined)
    }
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Retry: Vendor call' }))
    expect(api.requestSummary).toHaveBeenCalledTimes(1)
    // The row is not stuck on "Writing summary": the button comes back and the pill says Summary failed.
    expect(await screen.findByRole('button', { name: 'Retry: Vendor call' })).toBeEnabled()
    expect(screen.getByText('Summary failed')).toBeInTheDocument()
    expect(screen.queryByText('Writing summary')).not.toBeInTheDocument()
  })
})
