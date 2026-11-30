import '@testing-library/jest-dom/vitest'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  ApiError,
  createFakeProcessingApi,
  type FakeProcessingApi,
  type Job,
  type ProcessingApi,
  type ProcessingEvent,
  type ProcessingMeeting,
  type ProcessingScenario
} from '@api'
import { ProcessingScreen } from './processing-screen'

const NOW = new Date(2026, 10, 28, 18, 0)
let fake: FakeProcessingApi | null = null
beforeEach(() => vi.useFakeTimers({ toFake: ['Date'], now: NOW }))
afterEach(() => {
  fake?.dispose()
  fake = null
  vi.useRealTimers()
})

function setup(scenario: ProcessingScenario, props: Partial<Parameters<typeof ProcessingScreen>[0]> = {}) {
  fake = createFakeProcessingApi(scenario, undefined, NOW)
  const handlers = { onBack: vi.fn(), onNewRecording: vi.fn(), onOpenSettings: vi.fn(), onOpenMeeting: vi.fn(), onDeleted: vi.fn() }
  render(<ProcessingScreen api={fake} meetingId="mtg_1" {...handlers} {...props} />)
  return { api: fake, ...handlers, user: userEvent.setup() }
}

describe('Processing · Transcribing', () => {
  it('shows the design: badge with the percentage, the steps, the privacy line and the side panel', async () => {
    setup('processing-transcribing')
    expect(await screen.findByRole('heading', { level: 1, name: 'Budget check-in' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Transcribing 60%')
    expect(screen.getByText('Your mic transcribed')).toBeInTheDocument()
    expect(screen.getByText('1,812 words')).toBeInTheDocument()
    expect(screen.getByText('Transcribing computer audio')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Transcribing computer audio' })).toHaveAttribute('aria-valuenow', '60')
    expect(screen.getByText('Whisper runs on this PC. Nothing is uploaded at this step.')).toBeInTheDocument()
    expect(screen.getByText('You start it')).toBeInTheDocument()
    expect(screen.getByText('Today 15:30–15:52 · 22 min · Maria Santos, Ken Ito, Leo Park')).toBeInTheDocument()
    const panel = within(screen.getByRole('complementary', { name: 'Recording' }))
    expect(panel.getByText('Microphone Array (Realtek)')).toBeInTheDocument()
    expect(panel.getByText('Documents\\Meeting Notes')).toBeInTheDocument()
  })

  it('only offers Back to meetings, and it goes back', async () => {
    const { user, onBack } = setup('processing-transcribing')
    await screen.findByText('Transcribing computer audio')
    expect(screen.getAllByRole('button')).toHaveLength(1)
    await user.click(screen.getByRole('button', { name: 'Back to meetings' }))
    expect(onBack).toHaveBeenCalled()
  })

  it('shows the disk-full alert only when the recording stopped for that reason', async () => {
    setup('processing-transcribing', { diskFull: true })
    expect(await screen.findByRole('alert')).toHaveTextContent('Recording stopped because the disk is full')
    expect(screen.getByRole('alert')).toHaveTextContent('Tala saved everything up to 15:52 and is transcribing it now.')
  })

  it('has no alert otherwise', async () => {
    setup('processing-transcribing')
    await screen.findByText('Transcribing computer audio')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})

describe('Processing · Writing summary', () => {
  it('shows an indeterminate bar and the privacy line, and never offers to start anything', async () => {
    setup('processing-writing-summary')
    expect(await screen.findByText('Computer audio transcribed')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Writing summary')
    expect(screen.getByRole('progressbar', { name: 'Writing summary' })).not.toHaveAttribute('aria-valuenow')
    expect(screen.getByText('Only the transcript text goes to Claude. Your audio stays on this PC.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /generate|write summary|try again/i })).not.toBeInTheDocument()
  })
})

describe('Processing · Transcription failed', () => {
  it('out of memory: Try again transcribes again, Use base model asks for the base model once', async () => {
    const { api, user } = setup('processing-failed')
    const spy = vi.spyOn(api, 'transcribe')
    expect(await screen.findByText("Couldn't transcribe computer audio")).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Transcription failed')
    expect(screen.getByText('Stopped at 41%')).toBeInTheDocument()
    expect(screen.getByText('Whisper ran out of memory on this PC. The audio is saved, so nothing from the meeting is lost.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Use base model' }))
    expect(spy).toHaveBeenCalledWith('mtg_1', { whisper_model: 'base' })
    // The meeting is transcribing again: the failure is gone, and so are its buttons.
    expect((await screen.findAllByText('Waiting')).length).toBeGreaterThan(0)
    expect(screen.getByRole('status')).toHaveTextContent('Transcribing')
    expect(screen.queryByText("Couldn't transcribe computer audio")).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  })

  it('Try again sends no model', async () => {
    const { api, user } = setup('processing-failed')
    const spy = vi.spyOn(api, 'transcribe')
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(spy).toHaveBeenCalledWith('mtg_1', undefined)
  })

  it('silent recording: Delete meeting and New recording, nothing to try again', async () => {
    const { user, onNewRecording } = setup('processing-failed-silent')
    await screen.findByText('No sound on your mic')
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'New recording' }))
    expect(onNewRecording).toHaveBeenCalled()
  })

  it('no speech: Open settings goes to Settings', async () => {
    const { user, onOpenSettings } = setup('processing-failed-no-speech')
    await user.click(await screen.findByRole('button', { name: 'Open settings' }))
    expect(onOpenSettings).toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('recording interrupted: Transcribe now starts the transcription', async () => {
    const { api, user } = setup('processing-failed-recording-interrupted')
    const spy = vi.spyOn(api, 'transcribe')
    expect(await screen.findByText('Recording stopped early')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Transcribe now' }))
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('recording interrupted with no audio saved: Delete meeting instead of Transcribe now', async () => {
    setup('processing-failed-recording-lost')
    expect(await screen.findByText('No audio was saved')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Transcribe now' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete meeting' })).toBeInTheDocument()
  })

  it('shows what went wrong when Try again is refused, and keeps the screen', async () => {
    const { api, user } = setup('processing-failed')
    vi.spyOn(api, 'transcribe').mockRejectedValue(new ApiError(409, { code: 'MEETING_BUSY', message: 'Tala is still working on this meeting. Wait for it to finish.', details: {} }))
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala couldn't start the transcription")
    expect(screen.getByRole('alert')).toHaveTextContent('Wait for it to finish.')
    expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('presses Try again once even when clicked twice', async () => {
    const { api, user } = setup('processing-failed')
    const spy = vi.spyOn(api, 'transcribe').mockImplementation(() => new Promise(() => undefined))
    await user.dblClick(await screen.findByRole('button', { name: 'Try again' }))
    expect(spy).toHaveBeenCalledTimes(1)
  })
})

describe('Delete meeting', () => {
  it('asks first, names the meeting, and deletes only after the confirmation', async () => {
    const { api, user, onDeleted } = setup('processing-failed-silent')
    const spy = vi.spyOn(api, 'deleteMeeting')
    await user.click(await screen.findByRole('button', { name: 'Delete meeting' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete “Budget check-in”?' })
    expect(within(dialog).getByText("Tala removes its audio, transcript and summary from this PC. This can't be undone.")).toBeInTheDocument()
    expect(spy).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(spy).not.toHaveBeenCalled()
    expect(onDeleted).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Delete meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete meeting' }))
    await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1))
    expect(spy).toHaveBeenCalledWith('mtg_1')
  })

  it('shows the reason in the dialog when Windows keeps a file open, and stays', async () => {
    const { api, user, onDeleted } = setup('processing-failed-silent')
    vi.spyOn(api, 'deleteMeeting').mockRejectedValue(new ApiError(409, { code: 'FILE_IN_USE', message: 'Windows has a meeting file open in another program. Close it, then try again.', details: {} }))
    await user.click(await screen.findByRole('button', { name: 'Delete meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete meeting' }))
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('Windows has a meeting file open')
    expect(onDeleted).not.toHaveBeenCalled()
  })
})

// A hand-driven API: the test decides what the backend says and when.
function stubApi(first: ProcessingMeeting, job: Job | null) {
  const listeners = new Set<(e: ProcessingEvent) => void>()
  let current = first
  const api = {
    getMeeting: vi.fn<ProcessingApi['getMeeting']>(async () => current),
    getJob: vi.fn<ProcessingApi['getJob']>(async () => {
      if (!job) throw new ApiError(404, { code: 'NOT_FOUND', message: 'No job.', details: {} })
      return job
    }),
    transcribe: vi.fn<ProcessingApi['transcribe']>(async () => ({ job_id: 'job_2' })),
    deleteMeeting: vi.fn<ProcessingApi['deleteMeeting']>(async () => undefined),
    subscribe: vi.fn<ProcessingApi['subscribe']>((l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    })
  }
  return { api, emit: (e: ProcessingEvent) => listeners.forEach((l) => l(e)), set: (m: ProcessingMeeting) => (current = m) }
}

const base: ProcessingMeeting = {
  id: 'mtg_1',
  title: 'Budget check-in',
  started_at: '2026-11-28T15:30:00Z',
  ended_at: '2026-11-28T15:52:00Z',
  duration_s: 1320,
  attendees: 'Maria Santos',
  status: 'transcribing',
  error: null,
  active_job_id: 'job_1',
  folder_path: 'C:\\Users\\maria\\Documents\\Meeting Notes\\x',
  tracks: [
    { track: 'me', file: 'mic.wav', device_name: 'Mic', size_bytes: 1, state: 'running', percent: 10, words: null, talk_s: null },
    { track: 'others', file: 'computer.wav', device_name: 'Speakers', size_bytes: 1, state: 'pending', percent: 0, words: null, talk_s: null }
  ]
}
const running: Job = {
  id: 'job_1',
  kind: 'transcribe',
  meeting_id: 'mtg_1',
  state: 'running',
  stage: 'transcribing',
  percent: 5,
  tracks: [
    { track: 'me', state: 'running', percent: 10, words: null },
    { track: 'others', state: 'pending', percent: 0, words: null }
  ],
  whisper_model: 'small',
  message: null,
  error: null,
  created_at: '2026-11-28T15:53:00Z',
  started_at: '2026-11-28T15:53:00Z',
  finished_at: null
}

describe('live progress', () => {
  it('follows job.progress and announces the percentage in the status badge', async () => {
    const { api, emit } = stubApi(base, running)
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    expect(await screen.findByText('Transcribing your mic')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Transcribing 10%')

    act(() => emit({ type: 'job.progress', data: { ...running, tracks: [{ track: 'me', state: 'running', percent: 45, words: null }, running.tracks![1]] } }))
    expect(screen.getByRole('status')).toHaveTextContent('Transcribing 45%')
    expect(screen.getByRole('progressbar', { name: 'Transcribing your mic' })).toHaveAttribute('aria-valuenow', '45')
  })

  it('ignores progress that belongs to another meeting', async () => {
    const { api, emit } = stubApi(base, running)
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    await screen.findByText('Transcribing your mic')
    act(() => emit({ type: 'job.progress', data: { ...running, meeting_id: 'mtg_other', tracks: [{ track: 'me', state: 'running', percent: 99, words: null }, running.tracks![1]] } }))
    expect(screen.getByRole('status')).toHaveTextContent('Transcribing 10%')
  })

  it('hands over to the Meeting screen once, when the transcript is ready, and starts nothing', async () => {
    const { api, emit, set } = stubApi(base, running)
    const onOpenMeeting = vi.fn()
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={onOpenMeeting} onDeleted={vi.fn()} />)
    await screen.findByText('Transcribing your mic')
    expect(onOpenMeeting).not.toHaveBeenCalled()

    set({ ...base, status: 'transcript_ready', active_job_id: null })
    act(() => emit({ type: 'job.done', data: { job_id: 'job_1', kind: 'transcribe', meeting_id: 'mtg_1', status: 'transcript_ready' } }))
    act(() => emit({ type: 'meeting.updated', data: { meeting_id: 'mtg_1', status: 'transcript_ready' } }))
    await waitFor(() => expect(onOpenMeeting).toHaveBeenCalledWith('mtg_1'))
    expect(onOpenMeeting).toHaveBeenCalledTimes(1)
    expect(Object.keys(api)).not.toContain('requestSummary')
  })

  it('moves to the failure when the job fails', async () => {
    const { api, emit, set } = stubApi(base, running)
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    await screen.findByText('Transcribing your mic')
    set({
      ...base,
      status: 'transcription_failed',
      active_job_id: null,
      error: { code: 'TRANSCRIPTION_ERROR', message: 'Whisper stopped.', at: '2026-11-28T15:55:00Z', details: { track: 'me', percent: 45 } },
      tracks: [{ ...base.tracks[0], state: 'failed', percent: 45 }, base.tracks[1]]
    })
    act(() => emit({ type: 'job.failed', data: { job_id: 'job_1', kind: 'transcribe', meeting_id: 'mtg_1', error: { code: 'TRANSCRIPTION_ERROR', message: 'Whisper stopped.', details: {} } } }))
    expect(await screen.findByText("Couldn't transcribe your mic")).toBeInTheDocument()
    expect(screen.getByText('Stopped at 45%')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Transcription failed')
  })
})

describe('when Tala does not answer', () => {
  it('says so, and Try again loads the meeting', async () => {
    const { api, set } = stubApi(base, running)
    api.getMeeting.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    const user = userEvent.setup()
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala isn't responding")
    set(base)
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Budget check-in' })).toBeInTheDocument()
  })

  it('says the meeting is gone when the backend cannot find it', async () => {
    const { api } = stubApi(base, running)
    api.getMeeting.mockRejectedValue(new ApiError(404, { code: 'NOT_FOUND', message: 'No meeting.', details: {} }))
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala can't find this meeting")
    expect(screen.getByRole('button', { name: 'Back to meetings' })).toBeInTheDocument()
  })

  it('the offline scenario shows the same alert', async () => {
    setup('processing-offline')
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala isn't responding")
  })
})

describe('Delete meeting, with the backend announcing meeting.deleted first', () => {
  it('goes back to Meetings without flashing "can\'t find this meeting"', async () => {
    const failed: ProcessingMeeting = { ...base, status: 'transcription_failed', active_job_id: null, error: { code: 'SILENT_RECORDING', message: 'Silent.', at: '2026-11-28T15:55:00Z', details: {} } }
    const { api, emit } = stubApi(failed, null)
    api.deleteMeeting.mockImplementation(async () => {
      emit({ type: 'meeting.deleted', data: { meeting_id: 'mtg_1' } })
    })
    const onDeleted = vi.fn()
    const user = userEvent.setup()
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={onDeleted} />)
    await user.click(await screen.findByRole('button', { name: 'Delete meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete meeting' }))
    await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1))
    expect(screen.queryByText("Tala can't find this meeting")).not.toBeInTheDocument()
  })

  it('if the delete then fails (the 204 was lost), it shows the meeting is gone, not a meeting that no longer exists', async () => {
    const failed: ProcessingMeeting = { ...base, status: 'transcription_failed', active_job_id: null, error: { code: 'SILENT_RECORDING', message: 'Silent.', at: '2026-11-28T15:55:00Z', details: {} } }
    const { api, emit } = stubApi(failed, null)
    api.deleteMeeting.mockImplementation(async () => {
      emit({ type: 'meeting.deleted', data: { meeting_id: 'mtg_1' } })
      throw new TypeError('Failed to fetch')
    })
    const onDeleted = vi.fn()
    const user = userEvent.setup()
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={onDeleted} />)
    await user.click(await screen.findByRole('button', { name: 'Delete meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete meeting' }))
    expect(await screen.findByText("Tala can't find this meeting")).toBeInTheDocument()
    expect(onDeleted).not.toHaveBeenCalled()
  })

  it('a delete that fails with no meeting.deleted event keeps the meeting and says why', async () => {
    const failed: ProcessingMeeting = { ...base, status: 'transcription_failed', active_job_id: null, error: { code: 'SILENT_RECORDING', message: 'Silent.', at: '2026-11-28T15:55:00Z', details: {} } }
    const { api } = stubApi(failed, null)
    api.deleteMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
    const user = userEvent.setup()
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: 'Delete meeting' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete meeting' }))
    expect(await screen.findByText("Tala isn't answering. Try again in a moment.")).toBeInTheDocument()
    expect(screen.queryByText("Tala can't find this meeting")).not.toBeInTheDocument()
  })

  it('still shows the meeting is gone when it is deleted somewhere else', async () => {
    const { api, emit } = stubApi(base, running)
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    await screen.findByText('Transcribing your mic')
    act(() => emit({ type: 'meeting.deleted', data: { meeting_id: 'mtg_1' } }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala can't find this meeting")
  })
})

describe('Open settings', () => {
  it('is left out until the app has a Settings screen to open', async () => {
    fake = createFakeProcessingApi('processing-failed-no-speech', undefined, NOW)
    render(<ProcessingScreen api={fake} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    expect(await screen.findByText('No speech on computer audio')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Open settings' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})

describe('Try again stays pressed until the meeting reloads', () => {
  it('keeps the button disabled between the 202 and the new state', async () => {
    const failed: ProcessingMeeting = { ...base, status: 'transcription_failed', active_job_id: null, error: { code: 'TRANSCRIPTION_ERROR', message: 'x', at: '2026-11-28T15:55:00Z', details: { track: 'me', percent: 10 } } }
    const { api } = stubApi(failed, null)
    const user = userEvent.setup()
    render(<ProcessingScreen api={api} meetingId="mtg_1" onBack={vi.fn()} onNewRecording={vi.fn()} onOpenMeeting={vi.fn()} onDeleted={vi.fn()} />)
    const button = await screen.findByRole('button', { name: 'Try again' })
    // The reload that follows the 202 has not answered yet: the button must not come back to life.
    api.getMeeting.mockImplementationOnce(() => new Promise(() => undefined))
    await user.click(button)
    await waitFor(() => expect(api.transcribe).toHaveBeenCalled())
    await waitFor(() => expect(api.getMeeting).toHaveBeenCalledTimes(2))
    expect(screen.getByRole('button', { name: 'Try again' })).toBeDisabled()
  })
})
