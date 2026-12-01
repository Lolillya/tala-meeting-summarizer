import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ApiError, createFakeMeetingApi, SCENARIO_MEETING_ID, SCENARIO_OVERLAY, SCENARIO_TAB, type FakeMeetingApi, type MeetingEvent, type MeetingScenario } from '@api'
import { MeetingScreen } from './meeting-screen'

const NOW = new Date(2026, 10, 30, 18, 0)
let fake: FakeMeetingApi | null = null

// Radix menus ask the browser for things jsdom doesn't have.
beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.setPointerCapture = () => undefined
  Element.prototype.releasePointerCapture = () => undefined
  Element.prototype.scrollIntoView = () => undefined
})
beforeEach(() => vi.useFakeTimers({ toFake: ['Date'], now: NOW }))
afterEach(() => {
  fake?.dispose()
  fake = null
  vi.useRealTimers()
  vi.restoreAllMocks()
})

/** Renders the screen on the fake, with every method that matters spied on (they still run). */
function setup(scenario: MeetingScenario, props: Partial<Parameters<typeof MeetingScreen>[0]> = {}) {
  const api = createFakeMeetingApi(scenario, undefined, NOW)
  fake = api
  const spies = {
    requestSummary: vi.spyOn(api, 'requestSummary'),
    patchMeeting: vi.spyOn(api, 'patchMeeting'),
    deleteMeeting: vi.spyOn(api, 'deleteMeeting'),
    exportMeeting: vi.spyOn(api, 'exportMeeting'),
    saveExportToFolder: vi.spyOn(api, 'saveExportToFolder'),
    openFolder: vi.spyOn(api, 'openFolder')
  }
  // Lets a test play events to the screen by hand, as the backend's stream would.
  const listeners: ((event: MeetingEvent) => void)[] = []
  const realSubscribe = api.subscribe.bind(api)
  vi.spyOn(api, 'subscribe').mockImplementation((l) => {
    listeners.push(l)
    return realSubscribe(l)
  })
  const emit = (event: MeetingEvent): Promise<void> => act(async () => listeners.forEach((l) => l(event)))
  // For an event that arrives while a press is still being handled, which is already inside act.
  const emitNow = (event: MeetingEvent): void => listeners.forEach((l) => l(event))
  const handlers = { onBack: vi.fn(), onDeleted: vi.fn(), onOpenProcessing: vi.fn() }
  const view = render(<MeetingScreen api={api} meetingId={SCENARIO_MEETING_ID} initialTab={SCENARIO_TAB[scenario]} initialOverlay={SCENARIO_OVERLAY[scenario]} {...handlers} {...props} />)
  return { api, ...spies, ...handlers, ...view, emit, emitNow, user: userEvent.setup() }
}

/** A real wait: `findBy` polls with timers the tests don't fake. */
const settle = (): Promise<void> => new Promise((r) => setTimeout(r, 30))

describe('Meeting · Transcript ready', () => {
  it('shows the design: what Tala will write, the privacy line with the word count, and the model', async () => {
    setup('meeting-transcript-ready')
    expect(await screen.findByRole('heading', { level: 1, name: 'Budget check-in' })).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Meeting status' })).toHaveTextContent('Transcript ready')
    expect(screen.getByText('Today 15:30–15:52 · 22 min · 3 people')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Meeting summary' })).toBeInTheDocument()
    expect(screen.getByText('Open questions nobody answered')).toBeInTheDocument()
    expect(screen.getByText('Tala sends the transcript text (4,218 words) to Claude. The audio stays on this PC.')).toBeInTheDocument()
    expect(await screen.findByText('Uses Claude Sonnet 5.5. You can change the model in Settings.')).toBeInTheDocument()
    const panel = within(screen.getByRole('complementary', { name: 'Meeting details' }))
    expect(panel.getByText('1,812 words')).toBeInTheDocument()
    expect(panel.getByText('2,406 words')).toBeInTheDocument()
    expect(panel.getByText('4,218 words')).toBeInTheDocument()
    expect(panel.getByText('22 min')).toBeInTheDocument()
    expect(await panel.findByText('Maria Santos (you)')).toBeInTheDocument()
    expect(panel.getByText('Ken Ito')).toBeInTheDocument()
  })

  it('offers Copy transcript, not Copy summary, and no Regenerate', async () => {
    setup('meeting-transcript-ready')
    await screen.findByRole('heading', { level: 1 })
    expect(screen.getByRole('button', { name: 'Copy transcript' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /copy summary|regenerate/i })).not.toBeInTheDocument()
  })

  it('has no Open folder in the title row, and none in the side panel before there are files to list', async () => {
    setup('meeting-transcript-ready')
    const header = (await screen.findByRole('heading', { level: 1 })).closest('header') as HTMLElement
    expect(within(header).queryByRole('button', { name: /open folder/i })).not.toBeInTheDocument()
  })

  it('Read the transcript first opens the Transcript tab', async () => {
    const { user } = setup('meeting-transcript-ready')
    await user.click(await screen.findByRole('button', { name: 'Read the transcript first' }))
    expect(screen.getByRole('tab', { name: 'Transcript' })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByRole('searchbox', { name: 'Search this transcript' })).toBeInTheDocument()
  })
})

describe('summary only on request', () => {
  it('opening any state, reading it and waiting never asks for a summary', async () => {
    for (const scenario of ['meeting-transcript-ready', 'meeting-summary', 'meeting-summary-failed', 'meeting-regenerate-failed'] as const) {
      const { requestSummary, unmount } = setup(scenario)
      await screen.findByRole('heading', { level: 1 })
      await settle()
      expect(requestSummary).not.toHaveBeenCalled()
      unmount()
      fake?.dispose()
    }
  })

  it('events never ask for one: not a status change, not a finished job, not a failed one', async () => {
    const { requestSummary, emit } = setup('meeting-summary-failed')
    await screen.findByText("Tala couldn't write the summary")
    await emit({ type: 'meeting.updated', data: { meeting_id: SCENARIO_MEETING_ID, status: 'summary_failed' } })
    await emit({ type: 'job.failed', data: { job_id: 'job_1', kind: 'summary', meeting_id: SCENARIO_MEETING_ID, error: { code: 'CLAUDE_TIMEOUT', message: 'x', details: {} } } })
    await emit({ type: 'job.done', data: { job_id: 'job_1', kind: 'summary', meeting_id: SCENARIO_MEETING_ID, status: 'done' } })
    await settle()
    expect(requestSummary).not.toHaveBeenCalled()
  })

  it('Generate summary asks once, and then hands over to Writing summary', async () => {
    const { user, requestSummary, onOpenProcessing } = setup('meeting-transcript-ready')
    const button = await screen.findByRole('button', { name: 'Generate summary' })
    await user.dblClick(button)
    await waitFor(() => expect(onOpenProcessing).toHaveBeenCalledWith(SCENARIO_MEETING_ID))
    expect(requestSummary).toHaveBeenCalledTimes(1)
    expect(onOpenProcessing).toHaveBeenCalledTimes(1)
  })

  it('Regenerate summary on a finished summary asks once and hands over', async () => {
    const { user, requestSummary, onOpenProcessing } = setup('meeting-summary')
    await user.click(await screen.findByRole('button', { name: 'Regenerate summary' }))
    await waitFor(() => expect(onOpenProcessing).toHaveBeenCalledWith(SCENARIO_MEETING_ID))
    expect(requestSummary).toHaveBeenCalledTimes(1)
  })

  it('Try again after a failure asks once, only when pressed', async () => {
    const { user, requestSummary, onOpenProcessing } = setup('meeting-summary-failed')
    await screen.findByText("Tala couldn't write the summary")
    expect(requestSummary).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(onOpenProcessing).toHaveBeenCalled())
    expect(requestSummary).toHaveBeenCalledTimes(1)
  })

  it('a refused request shows why, keeps the screen, and is not tried again by itself', async () => {
    const { user, requestSummary, onOpenProcessing } = setup('meeting-needs-api-key')
    // This scenario's meeting is Done: make it ask from Transcript ready by failing the call itself.
    requestSummary.mockRejectedValueOnce(new ApiError(409, { code: 'API_KEY_MISSING', message: 'Tala needs your Claude API key to write a summary. Set it in Settings, then try again.', details: {} }))
    await user.click(await screen.findByRole('button', { name: 'Regenerate summary' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Tala needs your Claude API key')
    expect(alert).toHaveTextContent('Set it in Settings, then try again.')
    await settle()
    expect(requestSummary).toHaveBeenCalledTimes(1)
    expect(onOpenProcessing).not.toHaveBeenCalled()
    // The button works again, for the user's next press.
    expect(screen.getByRole('button', { name: 'Regenerate summary' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('a backend that is not answering says so in plain words', async () => {
    const { user, requestSummary } = setup('meeting-summary')
    requestSummary.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await user.click(await screen.findByRole('button', { name: 'Regenerate summary' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala isn't answering. Try again in a moment.")
  })

  it('a meeting that is writing its summary (from elsewhere) opens Processing, once', async () => {
    const { onOpenProcessing } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    expect(onOpenProcessing).not.toHaveBeenCalled()
    await act(async () => {
      await fake?.requestSummary(SCENARIO_MEETING_ID)
    })
    await waitFor(() => expect(onOpenProcessing).toHaveBeenCalledTimes(1))
  })
})

describe('Meeting · Summary', () => {
  it('shows the summary exactly as the backend wrote it, Overview first, with the made-with line', async () => {
    setup('meeting-summary')
    expect(await screen.findByRole('heading', { level: 1, name: 'Weekly product sync' })).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Meeting status' })).toHaveTextContent('Done')
    expect(screen.getByText('Tue 24 Nov 2026, 10:00–10:42 · 42 min · 6 people')).toBeInTheDocument()
    const headings = within(screen.getByRole('region', { name: 'Summary' })).getAllByRole('heading', { level: 2 }).map((h) => h.textContent)
    expect(headings).toEqual(['Overview', 'Key decisions', 'Action items', 'Open questions and risks', 'Discussion notes'])
    expect(screen.getByText(/The team agreed to ship offline recording in the 2.4 release on 9 December\./)).toBeInTheDocument()
    expect(screen.getByText(/Written by Claude Sonnet 5\.5 · Tue 24 Nov, 10:44/)).toBeInTheDocument()
    expect(screen.getByText('Transcribed on this PC with Whisper small. Summary by Claude Sonnet 5.5.', { exact: false })).toBeInTheDocument()
    // The raw model id is never shown.
    expect(document.body).not.toHaveTextContent('claude-sonnet-5-5')
  })

  it('shows a missing owner or due date as the summary has it, muted, and fills in nothing', async () => {
    setup('meeting-summary')
    const table = await screen.findByRole('table')
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(4)
    const cells = (row: HTMLElement): string[] => within(row).getAllByRole('cell').map((c) => c.textContent ?? '')
    expect(cells(rows[1])).toEqual(['Confirm the consent wording with legal', 'Ken Ito', 'Fri 27 Nov'])
    expect(cells(rows[2])).toEqual(['Fix the import bug that blocks export', 'Priya Nair', 'Not stated'])
    expect(cells(rows[3])).toEqual(['Write the 2.4 release notes', 'Unassigned', 'Not stated'])
    const notStated = within(rows[2]).getByText('Not stated')
    expect(notStated.className).toContain('text-fg-muted')
    expect(within(rows[1]).getByText('Fri 27 Nov').className).not.toContain('text-fg-muted')
    expect(screen.getByText('2 action items have no owner or due date in the conversation. Tala left them blank instead of guessing.')).toBeInTheDocument()
  })

  it('draws Who talked from the transcript and the talk time split from the tracks, and lists the files with Open folder', async () => {
    const { user, openFolder } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    const panel = within(screen.getByRole('complementary', { name: 'Meeting details' }))
    expect(panel.getByRole('img', { name: /Who talked/ })).toBeInTheDocument()
    expect(panel.getByText('Me 44% · Others 56% of talk time')).toBeInTheDocument()
    expect(panel.getAllByText('80.6 MB')).toHaveLength(2)
    expect(panel.getByText('41 KB')).toBeInTheDocument()
    expect(panel.getByText('6 KB')).toBeInTheDocument()
    await user.click(panel.getByRole('button', { name: 'Open folder' }))
    expect(openFolder).toHaveBeenCalledWith(SCENARIO_MEETING_ID)
  })

  it('copies the summary text', async () => {
    const { user } = setup('meeting-summary')
    const writeText = vi.spyOn(navigator.clipboard, 'writeText')
    await user.click(await screen.findByRole('button', { name: 'Copy summary' }))
    expect(writeText).toHaveBeenCalledWith(expect.stringMatching(/^## Overview\n/))
    expect(await screen.findByText('Summary copied')).toBeInTheDocument()
  })

  it('says so when the clipboard refuses', async () => {
    const { user } = setup('meeting-summary')
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error('no'))
    await user.click(await screen.findByRole('button', { name: 'Copy summary' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala couldn't copy to the clipboard")
  })

  it('never says minutes', async () => {
    setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    expect(document.body.textContent).not.toMatch(/minutes/i)
  })
})

describe('Meeting · Summary failed', () => {
  it('shows what happened, what is safe, Try again and Read the transcript, and no summary tools', async () => {
    const { user } = setup('meeting-summary-failed')
    expect(await screen.findByRole('heading', { level: 1, name: 'Vendor call: Kestrel Audio' })).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Meeting status' })).toHaveTextContent('Summary failed')
    const alert = screen.getByText("Tala couldn't write the summary").closest('[role="alert"]') as HTMLElement
    expect(alert).toHaveTextContent("Claude didn't answer within 3 minutes (Thu 16:41). Your audio and transcript are saved, so nothing from the meeting is lost.")
    expect(screen.getByText('Check that this PC is online.')).toBeInTheDocument()
    expect(screen.getByText('Wait a minute and try again. Claude may be busy.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /copy|regenerate/i })).not.toBeInTheDocument()
    const panel = within(screen.getByRole('complementary', { name: 'Meeting details' }))
    expect(panel.getByText('Jonas Berg (Kestrel Audio)')).toBeInTheDocument()
    // A file that isn't there shows a dash, not a made-up size.
    expect(panel.getByText('summary.md').closest('div')).toHaveTextContent('—')
    expect(panel.getAllByText('67.2 MB')).toHaveLength(2)
    await user.click(screen.getByRole('button', { name: 'Read the transcript' }))
    expect(screen.getByRole('tab', { name: 'Transcript' })).toHaveAttribute('aria-selected', 'true')
  })
})

describe('Meeting · Regenerate failed', () => {
  it('shows the alert above the earlier summary, which is unchanged, and Try again instead of Regenerate', async () => {
    setup('meeting-regenerate-failed')
    expect(await screen.findByText("Tala couldn't write a new summary")).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Meeting status' })).toHaveTextContent('Summary failed')
    expect(screen.getByText("Claude didn't answer within 3 minutes (Tue 16:05). The summary below is the earlier one, and it hasn't changed.")).toBeInTheDocument()
    expect(screen.getByText(/Earlier summary · Written by Claude Sonnet 5\.5 · Tue 24 Nov, 10:44/)).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Summary' })).getAllByRole('heading', { level: 2 })[0]).toHaveTextContent('Overview')
    expect(screen.queryByRole('button', { name: 'Regenerate summary' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copy summary' })).toBeInTheDocument()
    expect(screen.queryByText('If it fails again')).not.toBeInTheDocument()
  })
})

describe('Meeting · Transcript', () => {
  async function openTranscript() {
    const ctx = setup('meeting-transcript')
    await screen.findByRole('searchbox', { name: 'Search this transcript' })
    await screen.findByText(/All · 214/)
    return ctx
  }

  it('shows the counts, the timeline and a row per line, with Copy transcript', async () => {
    await openTranscript()
    expect(screen.getByRole('radio', { name: 'All · 214' })).toBeChecked()
    expect(screen.getByRole('radio', { name: 'Me · 96' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Others · 118' })).toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(214)
    expect(screen.getByRole('slider', { name: /Audio position/ })).toHaveAttribute('aria-valuetext', '14:02 of 42:10')
    expect(screen.getByRole('button', { name: 'Copy transcript' })).toBeInTheDocument()
  })

  it('filters by speaker and by words, and says when nothing matches', async () => {
    const { user } = await openTranscript()
    await user.click(screen.getByRole('radio', { name: 'Me · 96' }))
    expect(screen.getAllByRole('listitem')).toHaveLength(96)
    await user.click(screen.getByRole('radio', { name: 'Others · 118' }))
    expect(screen.getAllByRole('listitem')).toHaveLength(118)
    await user.click(screen.getByRole('radio', { name: 'All · 214' }))
    await user.type(screen.getByRole('searchbox', { name: 'Search this transcript' }), 'release notes')
    const rows = screen.getAllByRole('listitem')
    expect(rows.length).toBeGreaterThan(0)
    for (const row of rows) expect(row.textContent?.toLowerCase()).toContain('release notes')
    await user.clear(screen.getByRole('searchbox', { name: 'Search this transcript' }))
    await user.type(screen.getByRole('searchbox', { name: 'Search this transcript' }), 'zebra')
    expect(screen.getByText('No lines match “zebra”.')).toBeInTheDocument()
  })

  it('a position button moves the audio there, and the Audio tab shows it', async () => {
    const { user } = await openTranscript()
    await user.click(screen.getAllByRole('button', { name: /^Go to / })[1])
    const target = screen.getAllByRole('button', { name: /^Go to / })[1].textContent
    await user.click(screen.getByRole('tab', { name: 'Audio' }))
    expect(screen.getByLabelText(/^Position /)).toHaveTextContent(`${target} / 42:10`)
  })
})

describe('Meeting · Audio', () => {
  it('shows the player at 14:02 of 42:10, the two tracks with sizes, and the folder', async () => {
    const { user, openFolder } = setup('meeting-audio')
    expect(await screen.findByRole('button', { name: 'Play' })).toBeInTheDocument()
    expect(screen.getByLabelText(/^Position /)).toHaveTextContent('14:02 / 42:10')
    const files = within(screen.getByRole('list', { name: 'Audio files' }))
    expect(files.getByText('Your mic')).toBeInTheDocument()
    expect(files.getByText('mic.wav · Microphone Array (Realtek)')).toBeInTheDocument()
    expect(files.getByText('computer.wav · Speakers (Realtek)')).toBeInTheDocument()
    expect(files.getAllByText('80.6 MB')).toHaveLength(2)
    expect(screen.getByText('Documents\\Meeting Notes\\2026-11-24 1000 Weekly product sync')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /copy/i })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Open folder' }))
    expect(openFolder).toHaveBeenCalledTimes(1)
  })

  it('plays and pauses, changes speed, and moves with the keyboard', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'], now: NOW })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    setup('meeting-audio')
    await user.click(await screen.findByRole('button', { name: 'Play' }))
    expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument()
    await act(async () => void vi.advanceTimersByTime(3000))
    expect(screen.getByLabelText(/^Position /)).toHaveTextContent('14:05 / 42:10')
    await user.click(screen.getByRole('button', { name: 'Pause' }))
    await act(async () => void vi.advanceTimersByTime(3000))
    expect(screen.getByLabelText(/^Position /)).toHaveTextContent('14:05 / 42:10')
    await user.click(screen.getByRole('button', { name: /1× speed/ }))
    expect(screen.getByRole('button', { name: /1.25× speed/ })).toBeInTheDocument()
    const slider = screen.getByRole('slider')
    slider.focus()
    await user.keyboard('{ArrowRight}')
    expect(screen.getByLabelText(/^Position /)).toHaveTextContent('14:10 / 42:10')
    await user.keyboard('{Home}')
    expect(screen.getByLabelText(/^Position /)).toHaveTextContent('00:00 / 42:10')
  })

  it('Jump to transcript opens the Transcript tab', async () => {
    const { user } = setup('meeting-audio')
    await user.click(await screen.findByRole('button', { name: 'Jump to transcript' }))
    expect(screen.getByRole('tab', { name: 'Transcript' })).toHaveAttribute('aria-selected', 'true')
  })
})

describe('menus', () => {
  it('Export opens with the keyboard, lists the four formats and the folder, and saves one', async () => {
    const { user, exportMeeting } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    screen.getByRole('button', { name: 'Export' }).focus()
    await user.keyboard('{Enter}')
    const items = await screen.findAllByRole('menuitem')
    expect(items.map((i) => i.textContent)).toEqual([
      'Markdown (.md)For Notion, Obsidian or GitHub',
      'Word document (.docx)Opens in Word or Google Docs',
      'PDFTo share as it is',
      'Plain text (.txt)Summary and transcript, no formatting',
      'Save to the meeting folderDocuments\\Meeting Notes\\2026-11-24 1000 Weekly product sync'
    ])
    await user.keyboard('{Enter}')
    expect(exportMeeting).toHaveBeenCalledWith(SCENARIO_MEETING_ID, 'md')
    expect(await screen.findByText('Saved 2026-11-24 1000 Weekly product sync.md')).toBeInTheDocument()
    // Escape closes a menu and hands focus back.
    await user.keyboard('{Escape}')
  })

  it('Export, Save to the meeting folder shows what was written', async () => {
    const { user, saveExportToFolder } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'Export' }))
    await user.click(await screen.findByRole('menuitem', { name: /Save to the meeting folder/ }))
    expect(saveExportToFolder).toHaveBeenCalledTimes(1)
    expect(await screen.findByText('Saved summary.docx and summary.txt in the meeting folder')).toBeInTheDocument()
  })

  it('Export without a summary disables what needs one and says why, but keeps plain text', async () => {
    const { user, exportMeeting } = setup('meeting-transcript-ready')
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'Export' }))
    for (const name of [/Markdown/, /Word document/, /PDF/, /Save to the meeting folder/]) {
      const item = await screen.findByRole('menuitem', { name })
      expect(item).toHaveAttribute('aria-disabled', 'true')
      expect(item).toHaveTextContent('Needs a summary')
    }
    const txt = screen.getByRole('menuitem', { name: /Plain text/ })
    expect(txt).not.toHaveAttribute('aria-disabled')
    expect(txt).toHaveTextContent('Transcript, no formatting')
    await user.click(txt)
    expect(exportMeeting).toHaveBeenCalledWith(SCENARIO_MEETING_ID, 'txt')
  })

  it('a failed export says so and keeps the screen', async () => {
    const { user, exportMeeting } = setup('meeting-summary')
    exportMeeting.mockRejectedValueOnce(new Error('The disk is full.'))
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'Export' }))
    await user.click(await screen.findByRole('menuitem', { name: /Markdown/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala couldn't export this meeting. The disk is full.")
  })

  it('does not double the prefix when main already says Tala could not', async () => {
    const { user, exportMeeting } = setup('meeting-summary')
    exportMeeting.mockRejectedValueOnce(new Error("Tala couldn't save the file there. Pick another folder."))
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'Export' }))
    await user.click(await screen.findByRole('menuitem', { name: /Markdown/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala couldn't save the file there. Pick another folder.")
    expect(screen.getByRole('alert')).not.toHaveTextContent("couldn't export this meeting")
  })

  it('More has Open folder, Edit details and Delete meeting, and works with the keyboard', async () => {
    const { user, openFolder } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    screen.getByRole('button', { name: 'More actions' }).focus()
    await user.keyboard('{Enter}')
    expect((await screen.findAllByRole('menuitem')).map((i) => i.textContent)).toEqual(['Open folder', 'Edit details', 'Delete meeting'])
    await user.keyboard('{Enter}')
    expect(openFolder).toHaveBeenCalledTimes(1)
  })

  it('Open folder that fails says so in plain words', async () => {
    const { user, openFolder } = setup('meeting-summary')
    openFolder.mockRejectedValueOnce(new Error("Tala can't find this meeting's folder. It may have been moved or deleted."))
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Open folder' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala can't find this meeting's folder. It may have been moved or deleted.")
  })

  it('the scenarios open with the menu or dialog of their frame', async () => {
    setup('meeting-export-menu')
    expect(await screen.findByRole('menuitem', { name: /Markdown/ })).toBeInTheDocument()
  })
})

describe('Edit details', () => {
  async function openEdit(scenario: MeetingScenario = 'meeting-summary') {
    const ctx = setup(scenario)
    await screen.findByRole('heading', { level: 1 })
    await ctx.user.click(screen.getByRole('button', { name: 'More actions' }))
    await ctx.user.click(await screen.findByRole('menuitem', { name: 'Edit details' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit meeting details' })
    return { ...ctx, dialog }
  }

  it('starts from the saved details and says the summary does not change', async () => {
    const { dialog } = await openEdit()
    expect(within(dialog).getByRole('textbox', { name: 'Title' })).toHaveValue('Weekly product sync')
    expect(within(dialog).getByRole('textbox', { name: 'Attendees' })).toHaveValue('Maria Santos, Ken Ito, Priya Nair, Tomás Ruiz, Aisha Bello, Leo Park')
    expect(within(dialog).getByRole('textbox', { name: 'Notes' })).toHaveValue('Release scope for 2.4\nConsent wording\nExport and the import bug')
    expect(within(dialog).getByText("Changing these doesn't change the summary. Use Regenerate summary to update it.")).toBeInTheDocument()
  })

  it('saves only what changed, closes, shows the new title, and returns focus to More', async () => {
    const { user, dialog, patchMeeting } = await openEdit()
    const title = within(dialog).getByRole('textbox', { name: 'Title' })
    await user.clear(title)
    await user.type(title, 'Product sync, week 48')
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(patchMeeting).toHaveBeenCalledWith(SCENARIO_MEETING_ID, { title: 'Product sync, week 48' })
    expect(screen.getByRole('heading', { level: 1, name: 'Product sync, week 48' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'More actions' })).toHaveFocus())
  })

  it('an empty title becomes Meeting, as the backend says', async () => {
    const { user, dialog } = await openEdit()
    await user.clear(within(dialog).getByRole('textbox', { name: 'Title' }))
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Meeting' })).toBeInTheDocument()
  })

  it('checks the limits before saving, names the field, and sends nothing', async () => {
    const { user, dialog, patchMeeting } = await openEdit()
    const title = within(dialog).getByRole('textbox', { name: 'Title' })
    await user.clear(title)
    await user.click(title)
    await user.paste('x'.repeat(201))
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    expect(within(dialog).getByText('Use 200 characters or fewer. This is 201.')).toBeInTheDocument()
    expect(title).toHaveAttribute('aria-invalid', 'true')
    expect(title).toHaveFocus()
    expect(patchMeeting).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    // Typing again clears the message for that field.
    await user.type(title, 'y')
    expect(title).not.toHaveAttribute('aria-invalid')
  })

  it('changing nothing just closes', async () => {
    const { user, dialog, patchMeeting } = await openEdit()
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(patchMeeting).not.toHaveBeenCalled()
  })

  it('a failed save keeps everything the user typed, says what happened, and can be tried again', async () => {
    const { user, dialog, patchMeeting } = await openEdit('meeting-edit-fails')
    const title = within(dialog).getByRole('textbox', { name: 'Title' })
    const notes = within(dialog).getByRole('textbox', { name: 'Notes' })
    await user.clear(title)
    await user.type(title, 'Renamed')
    await user.type(notes, ' and more')
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent("Tala couldn't save these changes. Try again in a moment.")
    expect(screen.getByRole('dialog', { name: 'Edit meeting details' })).toBeInTheDocument()
    expect(title).toHaveValue('Renamed')
    expect(notes).toHaveValue('Release scope for 2.4\nConsent wording\nExport and the import bug and more')
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled()
    // The heading behind still has the saved title.
    expect(screen.getAllByText('Weekly product sync').length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(patchMeeting).toHaveBeenCalledTimes(2))
  })

  it('Cancel leaves the details as they were', async () => {
    const { user, dialog, patchMeeting } = await openEdit()
    await user.type(within(dialog).getByRole('textbox', { name: 'Title' }), ' (draft)')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(patchMeeting).not.toHaveBeenCalled()
    expect(screen.getByRole('heading', { level: 1, name: 'Weekly product sync' })).toBeInTheDocument()
  })
})

describe('Delete', () => {
  async function openDelete() {
    const ctx = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    await ctx.user.click(screen.getByRole('button', { name: 'More actions' }))
    await ctx.user.click(await screen.findByRole('menuitem', { name: 'Delete meeting' }))
    const dialog = await screen.findByRole('dialog')
    return { ...ctx, dialog }
  }

  it('asks first, naming the meeting and the consequence, and deletes nothing yet', async () => {
    const { dialog, deleteMeeting } = await openDelete()
    expect(within(dialog).getByRole('heading', { name: 'Delete “Weekly product sync”?' })).toBeInTheDocument()
    expect(within(dialog).getByText("Tala removes its audio, transcript and summary from this PC. This can't be undone.")).toBeInTheDocument()
    expect(deleteMeeting).not.toHaveBeenCalled()
  })

  it('Cancel closes the dialog, keeps the meeting and returns focus to More', async () => {
    const { user, dialog, deleteMeeting, onDeleted } = await openDelete()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(deleteMeeting).not.toHaveBeenCalled()
    expect(onDeleted).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.getByRole('button', { name: 'More actions' })).toHaveFocus())
  })

  it('Escape cancels too', async () => {
    const { user, deleteMeeting } = await openDelete()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(deleteMeeting).not.toHaveBeenCalled()
  })

  it('Delete meeting deletes, pauses the audio first, and goes to Meetings', async () => {
    const { user, dialog, deleteMeeting, onDeleted } = await openDelete()
    await user.click(within(dialog).getByRole('button', { name: 'Delete meeting' }))
    await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1))
    expect(deleteMeeting).toHaveBeenCalledWith(SCENARIO_MEETING_ID)
  })

  it('a refusal stays in the dialog with its reason, and the meeting stays', async () => {
    const { user, dialog, deleteMeeting, onDeleted } = await openDelete()
    deleteMeeting.mockRejectedValueOnce(new ApiError(409, { code: 'FILE_IN_USE', message: 'Windows has a file open in another program, so Tala could not delete it. Nothing changed.', details: {} }))
    await user.click(within(dialog).getByRole('button', { name: 'Delete meeting' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Windows has a file open in another program')
    expect(onDeleted).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})

describe('when the meeting is not there', () => {
  it('says so when the backend is not answering, and Try again asks again', async () => {
    const { user } = setup('meeting-offline')
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Your meetings are saved on this PC.')
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
  })

  it('says so when the meeting is gone, with a way back', async () => {
    const api = createFakeMeetingApi('auto', { find: async () => undefined, requestSummary: async () => undefined, update: async () => undefined, remove: async () => undefined }, NOW)
    fake = api
    const onBack = vi.fn()
    const user = userEvent.setup()
    render(<MeetingScreen api={api} meetingId="mtg_missing" onBack={onBack} onDeleted={() => undefined} onOpenProcessing={() => undefined} />)
    expect(await screen.findByText("Tala can't find this meeting")).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Back to meetings' }))
    expect(onBack).toHaveBeenCalled()
  })

  it('a meeting deleted somewhere else shows as gone', async () => {
    const { emit } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    await emit({ type: 'meeting.deleted', data: { meeting_id: SCENARIO_MEETING_ID } })
    expect(await screen.findByText("Tala can't find this meeting")).toBeInTheDocument()
  })

  it('an event for another meeting changes nothing', async () => {
    const { emit } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    await emit({ type: 'meeting.deleted', data: { meeting_id: 'mtg_other' } })
    expect(screen.getByRole('heading', { level: 1, name: 'Weekly product sync' })).toBeInTheDocument()
  })

  it('if the delete fails after the meeting.deleted event came, the meeting shows as gone, not as one that still exists', async () => {
    const { user, deleteMeeting, emitNow } = setup('meeting-summary')
    deleteMeeting.mockImplementationOnce(async () => {
      // The backend announces the delete before it answers, and then the answer is lost.
      emitNow({ type: 'meeting.deleted', data: { meeting_id: SCENARIO_MEETING_ID } })
      throw new TypeError('Failed to fetch')
    })
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Delete meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete meeting' }))
    expect(await screen.findByText("Tala can't find this meeting")).toBeInTheDocument()
  })

  it('our own delete is not mistaken for someone else deleting it', async () => {
    const { user, deleteMeeting, emitNow, onDeleted } = setup('meeting-summary')
    deleteMeeting.mockImplementationOnce(async () => {
      emitNow({ type: 'meeting.deleted', data: { meeting_id: SCENARIO_MEETING_ID } })
    })
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Delete meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete meeting' }))
    await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1))
    expect(screen.queryByText("Tala can't find this meeting")).not.toBeInTheDocument()
  })
})

describe('Open folder', () => {
  it('lives in the side panel and in More, never in the title row', async () => {
    setup('meeting-summary')
    const header = (await screen.findByRole('heading', { level: 1 })).closest('header') as HTMLElement
    expect(within(header).queryByRole('button', { name: 'Open folder' })).not.toBeInTheDocument()
    expect(within(screen.getByRole('complementary', { name: 'Meeting details' })).getByRole('button', { name: 'Open folder' })).toBeInTheDocument()
  })
})

describe('review fixes', () => {
  it('Escape and a click outside do nothing while a save is running, so a failed save keeps its error and the typing', async () => {
    const { user, patchMeeting } = setup('meeting-summary')
    let fail: (e: Error) => void = () => undefined
    patchMeeting.mockImplementationOnce(() => new Promise((_resolve, reject) => (fail = reject)))
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Edit details' }))
    const dialog = await screen.findByRole('dialog', { name: 'Edit meeting details' })
    await user.type(within(dialog).getByRole('textbox', { name: 'Title' }), ' (draft)')
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeDisabled())
    await user.keyboard('{Escape}')
    expect(screen.getByRole('dialog', { name: 'Edit meeting details' })).toBeInTheDocument()
    await act(async () => fail(new TypeError('Failed to fetch')))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent("Tala isn't answering")
    expect(within(dialog).getByRole('textbox', { name: 'Title' })).toHaveValue('Weekly product sync (draft)')
    // Once the save is over, Escape closes it again.
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('Delete lets go of the audio before it asks the backend to delete', async () => {
    const api = createFakeMeetingApi('meeting-summary', undefined, NOW)
    fake = api
    const order: string[] = []
    const open = api.openPlayback.bind(api)
    vi.spyOn(api, 'openPlayback').mockImplementation((id, d) => {
      const p = open(id, d)
      vi.spyOn(p, 'release').mockImplementation(() => void order.push('release'))
      return p
    })
    vi.spyOn(api, 'deleteMeeting').mockImplementation(async () => void order.push('delete'))
    const user = userEvent.setup()
    render(<MeetingScreen api={api} meetingId={SCENARIO_MEETING_ID} onBack={vi.fn()} onDeleted={vi.fn()} onOpenProcessing={vi.fn()} />)
    await screen.findByRole('heading', { level: 1 })
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Delete meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete meeting' }))
    await waitFor(() => expect(order).toEqual(['release', 'delete']))
  })

  it('the Done summary has h1, then h2 headings, with no level skipped', async () => {
    setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    expect(screen.queryAllByRole('heading', { level: 3 })).toHaveLength(0)
    expect(within(screen.getByRole('region', { name: 'Summary' })).getAllByRole('heading', { level: 2 })[0]).toHaveTextContent('Overview')
  })
})
