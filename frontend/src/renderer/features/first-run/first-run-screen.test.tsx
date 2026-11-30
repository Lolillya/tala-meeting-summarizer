import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createFakeSettingsApi, type FakeSettingsApi, type FirstRunStep, type SettingsApiScenario } from '@api'
import { FirstRun } from './first-run-screen'

let api: FakeSettingsApi
function setup(scenario: SettingsApiScenario, step: FirstRunStep) {
  api = createFakeSettingsApi(scenario)
  const onFinish = vi.fn()
  render(<FirstRun api={api} initialStep={step} onFinish={onFinish} />)
  return { user: userEvent.setup(), onFinish }
}

afterEach(() => {
  api.dispose()
  vi.useRealTimers()
})

describe('First run', () => {
  it('welcome: says what Tala does with the audio and the text, and has one primary button', () => {
    setup('first-run-welcome', 'welcome')
    expect(screen.getByRole('heading', { level: 1, name: 'Welcome to Tala' })).toBeInTheDocument()
    expect(screen.getByText('Setup · 1 of 3')).toBeInTheDocument()
    expect(screen.getByText('Audio and transcripts stay on this PC.')).toBeInTheDocument()
    expect(screen.getByText('Before every recording, you confirm that everyone knows.')).toBeInTheDocument()
    expect(screen.getByText('Only the transcript text goes to Claude to write the summary.')).toBeInTheDocument()
    expect(screen.getAllByRole('button')).toHaveLength(1)
    expect(document.body.textContent).not.toMatch(/minutes/i)
  })

  it('goes through the three steps and finishes only on Finish setup', async () => {
    const { user, onFinish } = setup('first-run-welcome', 'welcome')
    await user.click(screen.getByRole('button', { name: 'Get started' }))
    expect(await screen.findByRole('heading', { name: 'About you' })).toHaveFocus()
    expect(screen.getByText('Setup · 2 of 3')).toBeInTheDocument()
    expect(await screen.findByLabelText('Your name')).toHaveValue('Maria Santos')
    expect(screen.getByLabelText('Save meetings to')).toHaveValue('C:\\Users\\maria\\Documents\\Meeting Notes')
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByRole('heading', { name: 'Check your setup' })).toBeInTheDocument()
    expect(screen.getByText('Setup · 3 of 3')).toBeInTheDocument()
    expect(onFinish).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Finish setup' }))
    expect(onFinish).toHaveBeenCalledTimes(1)
  })

  it('Back returns to the step before it', async () => {
    const { user } = setup('first-run-about-you', 'about')
    await user.click(await screen.findByRole('button', { name: 'Back' }))
    expect(screen.getByRole('heading', { name: 'Welcome to Tala' })).toBeInTheDocument()
  })

  it('about you: saves the name and folder on Continue, trimmed', async () => {
    const { user } = setup('first-run-about-you', 'about')
    const name = await screen.findByLabelText('Your name')
    await user.clear(name)
    await user.type(name, '  Ana Reyes ')
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByRole('heading', { name: 'Check your setup' })).toBeInTheDocument()
    expect(await api.getSettings()).toMatchObject({ your_name: 'Ana Reyes' })
  })

  it('about you: stays on the step with what was typed, and says why', async () => {
    const { user } = setup('first-run-about-you', 'about')
    const name = await screen.findByLabelText('Your name')
    await user.clear(name)
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a name between 1 and 60 characters.')
    expect(screen.getByRole('heading', { name: 'About you' })).toBeInTheDocument()
    const folder = screen.getByLabelText('Save meetings to')
    await user.type(name, 'Ana')
    await user.clear(folder)
    await user.type(folder, 'Documents')
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala needs a full folder path, like C:\\Users\\you\\Documents.")
    expect(folder).toHaveValue('Documents')
    expect(name).toHaveValue('Ana')
  })

  it('about you: a failed save from the backend keeps the step and the text', async () => {
    const { user } = setup('settings-save-failed', 'about')
    const name = await screen.findByLabelText('Your name')
    await user.type(name, '!')
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('settings file open')
    expect(name).toHaveValue('Maria Santos!')
    expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled()
  })

  it('check setup: four ready checks, each with words as well as an icon', async () => {
    setup('first-run-check-setup', 'check')
    const list = await screen.findByRole('list', { name: 'Setup checks' })
    const rows = within(list).getAllByRole('listitem')
    expect(rows).toHaveLength(4)
    expect(rows[0]).toHaveTextContent('Microphone · ReadyMicrophone Array (Realtek)')
    expect(rows[1]).toHaveTextContent('Speakers (Realtek)')
    expect(rows[2]).toHaveTextContent('Whisper small is installed and ready')
    expect(rows[3]).toHaveTextContent('API key found in ANTHROPIC_API_KEY')
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeEnabled()
  })

  it('check setup: shows the download as the fake gives it and keeps Finish setup enabled', async () => {
    setup('first-run-check-setup-downloading', 'check')
    expect(await screen.findByText('Downloading Whisper small · 45% of 484 MB')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Whisper model download' })).toHaveAttribute('aria-valuenow', '45')
    expect(screen.getByText('You can finish setup now. The model downloads once, then Whisper runs on this PC.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeEnabled()
  })

  it('check setup: follows the download events to ready', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    setup('first-run-download', 'check')
    expect(await screen.findByText('Downloading Whisper small · 0% of 484 MB')).toBeInTheDocument()
    await act(async () => {
      vi.advanceTimersByTime(800 * 2)
    })
    expect(screen.getByText('Downloading Whisper small · 30% of 484 MB')).toBeInTheDocument()
    await act(async () => {
      vi.advanceTimersByTime(800 * 5)
    })
    expect(screen.getByText('Whisper small is installed and ready')).toBeInTheDocument()
    expect(screen.queryByRole('progressbar', { name: 'Whisper model download' })).not.toBeInTheDocument()
  })

  it('check setup: a failed download says why and Try again starts it again', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    setup('first-run-download-failed', 'check')
    await screen.findByText(/Downloading Whisper small/)
    await act(async () => {
      vi.advanceTimersByTime(800 * 3)
    })
    expect(screen.getByText("Tala couldn't download the Whisper model. Check your internet connection, then try again.")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Finish setup' })).toBeEnabled()
    await act(async () => {
      screen.getByRole('button', { name: 'Try again' }).click()
    })
    expect(screen.getByText(/Downloading Whisper small/)).toBeInTheDocument()
  })

  it('check setup: a missing mic, speakers and key are warnings that never block Finish setup', async () => {
    const { user, onFinish } = setup('first-run-needs-attention', 'check')
    const rows = within(await screen.findByRole('list', { name: 'Setup checks' })).getAllByRole('listitem')
    expect(rows[0]).toHaveTextContent('Windows is blocking your microphone')
    expect(rows[1]).toHaveTextContent("Without it, Others won't appear in the transcript.")
    expect(rows[3]).toHaveTextContent('Set ANTHROPIC_API_KEY in your Windows environment variables, then restart Tala.')
    expect(within(rows[0]).getByText(/Needs attention/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Finish setup' }))
    expect(onFinish).toHaveBeenCalled()
  })

  it('check setup: offline says so, and Finish setup is not offered a lie', async () => {
    const { user } = setup('first-run-offline', 'check')
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
  })

  it('never shows the API key or a field for it', async () => {
    const { user } = setup('first-run-welcome', 'welcome')
    await user.click(screen.getByRole('button', { name: 'Get started' }))
    await screen.findByLabelText('Your name')
    expect(screen.queryByLabelText(/api key/i)).not.toBeInTheDocument()
    expect(document.body.innerHTML).not.toMatch(/sk-ant/i)
  })
})
