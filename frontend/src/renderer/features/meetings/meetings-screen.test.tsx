import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createFakeMeetingsApi, type FakeMeetingsApi, type MeetingsScenario } from '@api'
import { MeetingsScreen } from './meetings-screen'

// Friday 27 Nov 2026, so the seed dates and "this week" are the same on every run.
const NOW = new Date(2026, 10, 27, 18, 0)
let api: FakeMeetingsApi

function setup(scenario: MeetingsScenario, initialQuery?: string) {
  vi.useFakeTimers({ toFake: ['Date'], now: NOW })
  api = createFakeMeetingsApi(scenario, NOW)
  const onNewRecording = vi.fn()
  render(<MeetingsScreen api={api} onNewRecording={onNewRecording} initialQuery={initialQuery} />)
  return { onNewRecording, user: userEvent.setup() }
}

const rowFor = (title: string): HTMLElement => screen.getByRole('button', { name: title }).closest('tr') as HTMLElement

afterEach(() => {
  api.dispose()
  vi.useRealTimers()
})

describe('Meetings list', () => {
  it('shows the week summary and a row per meeting with date, length, people and status', async () => {
    setup('meetings')
    expect(await screen.findByText('8 meetings this week · 5 h 35 min recorded')).toBeInTheDocument()
    expect(screen.getAllByRole('row')).toHaveLength(9)
    const budget = within(rowFor('Budget check-in'))
    expect(budget.getByText('Today, 15:30')).toBeInTheDocument()
    expect(budget.getByText('22 min')).toBeInTheDocument()
    expect(budget.getByText('3')).toBeInTheDocument()
    expect(budget.getByText('Writing summary')).toBeInTheDocument()
    expect(within(rowFor('Sprint planning')).getByText('1 h 12 min')).toBeInTheDocument()
    expect(within(rowFor('Vendor call: Kestrel Audio')).getByText('Thu 26 Nov, 16:00')).toBeInTheDocument()
  })

  it('names every status with words, and keeps the pills from wrapping or shrinking', async () => {
    setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    for (const label of ['Writing summary', 'Transcript ready', 'Done', 'Summary failed']) {
      const pill = screen.getAllByText(label)[0].closest('span') as HTMLElement
      expect(pill.className).toMatch(/whitespace-nowrap/)
      expect(pill.className).toMatch(/flex-none/)
    }
  })

  it('shows Write summary on Transcript ready and Retry on Summary failed, and nothing on the others', async () => {
    setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    expect(screen.getAllByRole('button', { name: /^Write summary:/ })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: /^Retry:/ })).toHaveLength(1)
  })

  it('writes a summary only when the user presses the button', async () => {
    const { user } = setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    const spy = vi.spyOn(api, 'requestSummary')
    expect(spy).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Write summary: Hiring sync: QA lead' }))
    expect(spy).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(within(rowFor('Hiring sync: QA lead')).getByText('Writing summary')).toBeInTheDocument())
  })

  it('turns the row into Writing summary at once, so Write summary cannot be pressed twice', async () => {
    const { user } = setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    const spy = vi.spyOn(api, 'requestSummary')
    await user.dblClick(screen.getByRole('button', { name: 'Write summary: Hiring sync: QA lead' }))
    expect(spy).toHaveBeenCalledTimes(1)
    expect(within(rowFor('Hiring sync: QA lead')).getByText('Writing summary')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Write summary:/ })).not.toBeInTheDocument()
  })

  it('never says "minutes"', async () => {
    const { user } = setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    await user.type(screen.getByRole('searchbox'), 'zzz')
    await screen.findByText(/No meetings match/)
    expect(document.body.textContent).not.toMatch(/\bminutes\b/i)
  })

  it('opens the Record screen from New recording', async () => {
    const { user, onNewRecording } = setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    await user.click(screen.getByRole('button', { name: 'New recording' }))
    expect(onNewRecording).toHaveBeenCalledTimes(1)
  })

  it('renders every status, long titles and many rows without breaking', async () => {
    setup('meetings-many')
    await screen.findByText('Live: partner demo')
    expect(screen.getAllByRole('row').length).toBeGreaterThan(50)
    for (const label of ['Recording', 'Saving audio', 'Transcribing', 'Transcription failed']) expect(screen.getAllByText(label).length).toBeGreaterThan(0)
    const long = screen.getByRole('button', { name: /^Quarterly planning for the platform migration/ })
    expect(long).toHaveAttribute('title', expect.stringContaining('second half of the year'))
    expect(long.className).toMatch(/truncate/)
  })
})

describe('search', () => {
  it('filters as you type and says how many were found', async () => {
    const { user } = setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    await user.type(screen.getByRole('searchbox', { name: 'Search meetings' }), 'sync')
    expect(await screen.findByText('2 meetings found')).toBeInTheDocument()
    expect(screen.getAllByRole('row')).toHaveLength(3)
    expect(screen.queryByText('Budget check-in')).not.toBeInTheDocument()
  })

  it('starts with the query a scenario gives it', async () => {
    setup('meetings-search', 'sync')
    expect(await screen.findByText('2 meetings found')).toBeInTheDocument()
    expect(screen.getByRole('searchbox')).toHaveValue('sync')
  })

  it('shows a no-results state with a way back, then the full list again', async () => {
    const { user } = setup('meetings-no-results', 'zebra')
    expect(await screen.findByText('No meetings match “zebra”')).toBeInTheDocument()
    expect(screen.getByText('No meetings found')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Show all meetings' }))
    expect(await screen.findByText('Hiring sync: QA lead')).toBeInTheDocument()
    expect(screen.getByRole('searchbox')).toHaveValue('')
  })

  it('clears with the X button inside the field', async () => {
    const { user } = setup('meetings-search', 'sync')
    await screen.findByText('2 meetings found')
    await user.click(screen.getByRole('button', { name: 'Clear search' }))
    expect(screen.getByRole('searchbox')).toHaveValue('')
    expect(await screen.findByText('8 meetings this week · 5 h 35 min recorded')).toBeInTheDocument()
  })
})

describe('empty and error states', () => {
  it('invites the first recording', async () => {
    const { user, onNewRecording } = setup('meetings-empty')
    expect(await screen.findByText('No meetings yet')).toBeInTheDocument()
    expect(screen.getByText('Record your first meeting. The audio, transcript and summary stay on this PC.')).toBeInTheDocument()
    expect(screen.getByText('No recordings yet')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Start a recording' }))
    expect(onNewRecording).toHaveBeenCalledTimes(1)
  })

  it('says so when Tala does not answer, and tries again', async () => {
    const { user } = setup('meetings-offline')
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
    const spy = vi.spyOn(api, 'listMeetings')
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(spy).toHaveBeenCalled())
  })

  it('shows the backend message when a summary is refused', async () => {
    const { user } = setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    vi.spyOn(api, 'requestSummary').mockRejectedValueOnce(new Error('network'))
    await user.click(screen.getByRole('button', { name: 'Retry: Vendor call: Kestrel Audio' }))
    expect(await screen.findByText("Tala couldn't start the summary")).toBeInTheDocument()
  })
})

describe('keyboard', () => {
  it('reaches the search, New recording, each row and each row action with Tab, and activates actions with Enter', async () => {
    const { user } = setup('meetings')
    await screen.findByText('Hiring sync: QA lead')
    const spy = vi.spyOn(api, 'requestSummary')
    await user.tab()
    expect(screen.getByRole('button', { name: 'New recording' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('searchbox')).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Budget check-in' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Hiring sync: QA lead' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Write summary: Hiring sync: QA lead' })).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('gives the open-meeting button a real button role, so Enter and Space work on it', async () => {
    const { user } = setup('meetings')
    await screen.findByText('Budget check-in')
    const open = screen.getByRole('button', { name: 'Budget check-in' })
    expect(open.tagName).toBe('BUTTON')
    open.focus()
    await user.keyboard('{Enter} ')
    expect(open).toHaveFocus()
  })
})

describe('Opening a row', () => {
  it('tells the app which meeting was opened, and does nothing else', async () => {
    const onOpenMeeting = vi.fn()
    vi.useFakeTimers({ toFake: ['Date'], now: NOW })
    api = createFakeMeetingsApi('meetings', NOW)
    render(<MeetingsScreen api={api} onNewRecording={vi.fn()} onOpenMeeting={onOpenMeeting} />)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Budget check-in' }))
    expect(onOpenMeeting).toHaveBeenCalledWith(expect.objectContaining({ title: 'Budget check-in', status: 'writing_summary' }))
    expect(onOpenMeeting).toHaveBeenCalledTimes(1)
  })
})
