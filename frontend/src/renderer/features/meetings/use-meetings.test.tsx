import '@testing-library/jest-dom/vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { MeetingListItem, MeetingsApi, MeetingUpdatedEvent } from '@api'
import { act } from '@testing-library/react'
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

function stub(status: MeetingListItem['status']) {
  const listeners = new Set<(e: MeetingUpdatedEvent) => void>()
  const api = {
    listMeetings: vi.fn<MeetingsApi['listMeetings']>(async () => [{ ...retryRow, status }]),
    requestSummary: vi.fn<MeetingsApi['requestSummary']>(async () => ({ job_id: 'job_1' })),
    subscribeMeetings: vi.fn<MeetingsApi['subscribeMeetings']>((l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    })
  }
  const emit = (s: MeetingListItem['status']): void => listeners.forEach((l) => l({ type: 'meeting.updated', data: { meeting_id: 'mtg_1', status: s } }))
  return { api, emit }
}

describe('Retry that fails fast', () => {
  it('goes back to Retry when the backend says the meeting is Summary failed again', async () => {
    // A fast failure sends writing_summary, then summary_failed.
    const { api, emit } = stub('summary_failed')
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Retry: Vendor call' }))
    expect(api.requestSummary).toHaveBeenCalledTimes(1)
    act(() => emit('writing_summary'))
    expect(screen.queryByRole('button', { name: 'Retry: Vendor call' })).not.toBeInTheDocument()
    act(() => emit('summary_failed'))
    expect(await screen.findByRole('button', { name: 'Retry: Vendor call' })).toBeEnabled()
    expect(screen.getByText('Summary failed')).toBeInTheDocument()
    expect(screen.queryByText('Writing summary')).not.toBeInTheDocument()
  })
})

describe('Write summary while the job has not started', () => {
  it('keeps the row on Writing summary after the 202 even when the list still says Transcript ready, until an event says otherwise', async () => {
    // The backend sets writing_summary only when the job runs; a queued meeting keeps its status.
    const { api, emit } = stub('transcript_ready')
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Write summary: Vendor call' }))
    await waitFor(() => expect(api.listMeetings.mock.calls.length).toBeGreaterThan(1))
    expect(screen.getByText('Writing summary')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Write summary: Vendor call' })).not.toBeInTheDocument()
    act(() => emit('done'))
    expect(await screen.findByRole('button', { name: 'Write summary: Vendor call' })).toBeInTheDocument()
  })
})

describe('A meeting.updated that moves a requested row on', () => {
  it('shows the new status at once, so Write summary cannot come back before the refetch answers (a press on a Done meeting would be a second Claude call)', async () => {
    const { api, emit } = stub('transcript_ready')
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Write summary: Vendor call' }))
    await waitFor(() => expect(api.listMeetings.mock.calls.length).toBeGreaterThan(1))
    // From here on the list answers slowly, so only the event can say what changed.
    api.listMeetings.mockImplementation(() => new Promise(() => undefined))
    act(() => emit('done'))
    expect(await screen.findByText('Done')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Write summary: Vendor call' })).not.toBeInTheDocument()
    expect(screen.queryByText('Writing summary')).not.toBeInTheDocument()
    expect(api.requestSummary).toHaveBeenCalledTimes(1)
  })

  it('does the same when the summary fails, so Retry is there and is the only way to ask again', async () => {
    const { api, emit } = stub('transcript_ready')
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Write summary: Vendor call' }))
    await waitFor(() => expect(api.listMeetings.mock.calls.length).toBeGreaterThan(1))
    api.listMeetings.mockImplementation(() => new Promise(() => undefined))
    act(() => emit('summary_failed'))
    expect(await screen.findByRole('button', { name: 'Retry: Vendor call' })).toBeEnabled()
    expect(api.requestSummary).toHaveBeenCalledTimes(1)
  })
})
