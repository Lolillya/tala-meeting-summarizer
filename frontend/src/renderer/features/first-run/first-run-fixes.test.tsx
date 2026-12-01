import { StrictMode } from 'react'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createFakeSettingsApi, type FakeSettingsApi, type FirstRunStep, type SettingsApiScenario } from '@api'
import { FirstRun } from './first-run-screen'

let api: FakeSettingsApi
function setup(scenario: SettingsApiScenario, step: FirstRunStep) {
  api = createFakeSettingsApi(scenario)
  render(<FirstRun api={api} initialStep={step} onFinish={vi.fn()} />)
  return userEvent.setup()
}

afterEach(() => {
  api.dispose()
  vi.useRealTimers()
})

describe('First run: Check setup announcements', () => {
  it('announces the download starting, failing and trying again, without the percentage', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    setup('first-run-download-failed', 'check')
    const live = await screen.findByRole('status')
    expect(live).toHaveTextContent('Transcription: downloading Whisper small')
    expect(live).not.toHaveTextContent('%')
    await act(async () => {
      vi.advanceTimersByTime(800 * 3)
    })
    expect(live).toHaveTextContent("Transcription: Whisper small didn't download. Tala couldn't download the Whisper model.")
    await act(async () => {
      screen.getByRole('button', { name: 'Try again' }).click()
    })
    expect(live).toHaveTextContent('Transcription: downloading Whisper small')
  })

  it('announces that the model is ready', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    setup('first-run-download', 'check')
    const live = await screen.findByRole('status')
    expect(live).toHaveTextContent('Transcription: downloading Whisper small')
    await act(async () => {
      vi.advanceTimersByTime(800 * 8)
    })
    expect(live).toHaveTextContent('Transcription: Whisper small is installed and ready')
  })
})

describe('First run: Check setup loading', () => {
  it('under StrictMode the model is asked for once', async () => {
    api = createFakeSettingsApi('first-run-check-setup-downloading')
    const download = vi.spyOn(api, 'downloadModel')
    render(
      <StrictMode>
        <FirstRun api={api} initialStep="check" onFinish={vi.fn()} />
      </StrictMode>
    )
    expect(await screen.findByText('Downloading Whisper small · 45% of 484 MB')).toBeInTheDocument()
    expect(download).toHaveBeenCalledTimes(1)
  })

  it('a "done" that arrives before the job snapshot is not undone by it', async () => {
    api = createFakeSettingsApi('first-run-check-setup-downloading')
    let release: () => void = () => undefined
    const real = api.getJob.bind(api)
    vi.spyOn(api, 'getJob').mockImplementation(async (id) => {
      const snapshot = await real(id)
      await new Promise<void>((resolve) => (release = resolve))
      return snapshot
    })
    let emit: Parameters<FakeSettingsApi['subscribeDownloads']>[0] = () => undefined
    vi.spyOn(api, 'subscribeDownloads').mockImplementation((listener) => {
      emit = listener
      return () => undefined
    })
    render(<FirstRun api={api} initialStep="check" onFinish={vi.fn()} />)
    await waitFor(() => expect(api.getJob).toHaveBeenCalled())
    await act(async () => emit({ type: 'job.done', data: { job_id: 'job_00000000000000000000000000000003', kind: 'model_download', meeting_id: null, status: null } }))
    expect(await screen.findByText('Whisper small is installed and ready')).toBeInTheDocument()
    await act(async () => release())
    expect(screen.getByText('Whisper small is installed and ready')).toBeInTheDocument()
    expect(screen.queryByText(/Downloading Whisper small/)).not.toBeInTheDocument()
  })
})

describe('First run: About you saving', () => {
  it('Back is off and Continue says Saving while the save is on its way, so Back cannot be followed by a step forward', async () => {
    api = createFakeSettingsApi('first-run-about-you')
    let release: () => void = () => undefined
    const real = api.patchSettings.bind(api)
    vi.spyOn(api, 'patchSettings').mockImplementation(async (patch) => {
      await new Promise<void>((resolve) => (release = resolve))
      return real(patch)
    })
    render(<FirstRun api={api} initialStep="about" onFinish={vi.fn()} />)
    const user = userEvent.setup()
    await screen.findByLabelText('Your name')
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(screen.getByRole('button', { name: 'Back' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Saving…' })).toBeDisabled()
    await act(async () => release())
    expect(await screen.findByRole('heading', { name: 'Check your setup' })).toBeInTheDocument()
  })

  it('an error with no field is an alert above the buttons that takes the focus, and not text under Your name', async () => {
    const user = setup('settings-save-failed', 'about')
    const name = await screen.findByLabelText('Your name')
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent("Tala couldn't save these")
    expect(alert).toHaveTextContent('settings file open')
    expect(alert.parentElement).toHaveFocus()
    // Nothing sits under the fields: the alert is the only one.
    expect(screen.getAllByRole('alert')).toHaveLength(1)
    expect(name).not.toHaveAttribute('aria-invalid')
    expect(alert.compareDocumentPosition(screen.getByRole('button', { name: 'Continue' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  describe('Change', () => {
    afterEach(() => {
      delete (window as { tala?: unknown }).tala
    })
    const withPicker = (pickFolder: () => Promise<string | null>) => {
      ;(window as { tala?: unknown }).tala = { pickFolder }
    }

    it('opens the folder picker and puts the chosen folder in the field', async () => {
      const pick = vi.fn().mockResolvedValue('D:\\Meetings')
      withPicker(pick)
      const user = setup('first-run-about-you', 'about')
      const folder = await screen.findByLabelText('Save meetings to')
      await user.click(screen.getByRole('button', { name: 'Change' }))
      await waitFor(() => expect(folder).toHaveValue('D:\\Meetings'))
      expect(pick).toHaveBeenCalledTimes(1)
    })

    it('leaves the field as it is when the picker is cancelled or fails', async () => {
      withPicker(() => Promise.resolve(null))
      const user = setup('first-run-about-you', 'about')
      const folder = await screen.findByLabelText('Save meetings to')
      const before = (folder as HTMLInputElement).value
      await user.click(screen.getByRole('button', { name: 'Change' }))
      withPicker(() => Promise.reject(new Error('boom')))
      await user.click(screen.getByRole('button', { name: 'Change' }))
      expect(folder).toHaveValue(before)
    })

    it('outside Electron puts the cursor in the path', async () => {
      const user = setup('first-run-about-you', 'about')
      await user.click(await screen.findByRole('button', { name: 'Change' }))
      expect(screen.getByLabelText('Save meetings to')).toHaveFocus()
    })
  })

  it('a failed Continue puts the cursor on the first field with a problem', async () => {
    const user = setup('first-run-about-you', 'about')
    const name = await screen.findByLabelText('Your name')
    await user.clear(name)
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(name).toHaveFocus()
    await user.type(name, 'Ana')
    const folder = screen.getByLabelText('Save meetings to')
    await user.clear(folder)
    await user.type(folder, 'Documents')
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(folder).toHaveFocus()
  })
})
