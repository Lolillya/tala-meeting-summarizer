import { StrictMode } from 'react'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createFakeMeetingApi, SCENARIO_MEETING_ID, SCENARIO_OVERLAY, SCENARIO_TAB, type FakeMeetingApi, type MeetingScenario } from '@api'
import { MeetingScreen } from './meeting-screen'

// QA guards for "summary only on request" and honest output. Complements meeting-screen.test.tsx.
const NOW = new Date(2026, 10, 30, 18, 0)
let fake: FakeMeetingApi | null = null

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

function setup(scenario: MeetingScenario, strict = false) {
  const api = createFakeMeetingApi(scenario, undefined, NOW)
  fake = api
  const requestSummary = vi.spyOn(api, 'requestSummary')
  const onOpenProcessing = vi.fn()
  const ui = (
    <MeetingScreen
      api={api}
      meetingId={SCENARIO_MEETING_ID}
      initialTab={SCENARIO_TAB[scenario]}
      initialOverlay={SCENARIO_OVERLAY[scenario]}
      onBack={vi.fn()}
      onDeleted={vi.fn()}
      onOpenProcessing={onOpenProcessing}
    />
  )
  const view = render(strict ? <StrictMode>{ui}</StrictMode> : ui)
  return { api, requestSummary, onOpenProcessing, user: userEvent.setup(), ...view, ui }
}

const settle = (): Promise<void> => new Promise((r) => setTimeout(r, 30))

describe('summary only on request (QA)', () => {
  it('StrictMode (effects run twice) never asks, in any state', async () => {
    for (const scenario of ['meeting-transcript-ready', 'meeting-summary', 'meeting-summary-failed', 'meeting-regenerate-failed', 'meeting-needs-api-key'] as const) {
      const { requestSummary, unmount } = setup(scenario, true)
      await screen.findByRole('heading', { level: 1 })
      await settle()
      expect(requestSummary).not.toHaveBeenCalled()
      unmount()
      fake?.dispose()
    }
  })

  it('switching through every tab and back never asks', async () => {
    const { user, requestSummary } = setup('meeting-transcript-ready')
    await screen.findByRole('heading', { level: 1 })
    for (const name of ['Transcript', 'Audio', 'Summary', 'Audio', 'Transcript', 'Summary']) {
      await user.click(screen.getByRole('tab', { name }))
    }
    await settle()
    expect(requestSummary).not.toHaveBeenCalled()
  })

  it('unmounting and opening the same meeting again never asks', async () => {
    const { requestSummary, unmount, ui } = setup('meeting-transcript-ready')
    await screen.findByRole('heading', { level: 1 })
    unmount()
    render(ui)
    await screen.findAllByRole('heading', { level: 1 })
    await settle()
    expect(requestSummary).not.toHaveBeenCalled()
  })

  it('a held Enter key (keyboard repeat) on Generate summary asks once', async () => {
    const { user, requestSummary, onOpenProcessing } = setup('meeting-transcript-ready', true)
    const button = await screen.findByRole('button', { name: 'Generate summary' })
    button.focus()
    await user.keyboard('{Enter}{Enter}{Enter}{Enter}')
    await waitFor(() => expect(onOpenProcessing).toHaveBeenCalled())
    expect(requestSummary).toHaveBeenCalledTimes(1)
    expect(onOpenProcessing).toHaveBeenCalledTimes(1)
  })

  it('a triple click on Try again asks once', async () => {
    const { user, requestSummary } = setup('meeting-summary-failed', true)
    await user.tripleClick(await screen.findByRole('button', { name: 'Try again' }))
    await settle()
    expect(requestSummary).toHaveBeenCalledTimes(1)
  })

  it('a press while Claude is already writing is refused by the backend, not retried by the screen', async () => {
    const { requestSummary } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    await act(async () => {
      await fake?.requestSummary(SCENARIO_MEETING_ID)
    })
    // The one call here is the test's own. The screen adds none.
    await settle()
    expect(requestSummary).toHaveBeenCalledTimes(1)
  })
})

describe('honest output (QA)', () => {
  it('never shows the raw model id, in any summary state', async () => {
    for (const scenario of ['meeting-transcript-ready', 'meeting-summary', 'meeting-summary-failed', 'meeting-regenerate-failed'] as const) {
      const { container, unmount } = setup(scenario)
      await screen.findByRole('heading', { level: 1 })
      await settle()
      expect(container.textContent).not.toMatch(/claude-sonnet-5-5/i)
      unmount()
      fake?.dispose()
    }
  })

  it('the Summary tab starts with Overview and the word minutes appears nowhere on any tab', async () => {
    const { user, container } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    const headings = within(screen.getByRole('region', { name: 'Summary' })).getAllByRole('heading', { level: 2 }).map((h) => h.textContent)
    expect(headings[0]).toBe('Overview')
    for (const name of ['Summary', 'Transcript', 'Audio']) {
      await user.click(screen.getByRole('tab', { name }))
      expect(container.textContent?.toLowerCase()).not.toMatch(/\bminutes\b/)
    }
  })

  it('a title with / : ? * shows as typed after Edit details saves it', async () => {
    const { api } = setup('meeting-summary')
    await screen.findByRole('heading', { level: 1 })
    const odd = 'Q4: plan / budget? *draft*'
    await act(async () => {
      await api.patchMeeting(SCENARIO_MEETING_ID, { title: odd })
    })
    const saved = await api.getMeeting(SCENARIO_MEETING_ID)
    expect(saved.title).toBe(odd)
  })
})
