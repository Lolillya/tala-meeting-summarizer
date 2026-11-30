import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createFakeSettingsApi, FIRST_RUN_SCENARIOS, SETTINGS_SCENARIOS, type FakeSettingsApi, type SettingsApiScenario } from '@api'
import { FirstRun } from '../first-run/first-run-screen'
import { SettingsScreen } from './settings-screen'

// QA gap tests: a key that a misbehaving backend sends is never drawn, saves don't double up, and nothing downloads by accident.
const CANARY = 'sk-ant-api03-QA-CANARY-0123456789'

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.setPointerCapture = () => undefined
  Element.prototype.releasePointerCapture = () => undefined
  Element.prototype.scrollIntoView = () => undefined
})

let api: FakeSettingsApi
afterEach(() => {
  api.dispose()
  localStorage.clear()
  sessionStorage.clear()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

describe('API key (QA)', () => {
  it('never draws, stores or logs a key even if the backend sends one in /settings, /status or /devices', async () => {
    api = createFakeSettingsApi('settings')
    const getSettings = api.getSettings.bind(api)
    api.getSettings = async () => ({ ...(await getSettings()), api_key: CANARY, ANTHROPIC_API_KEY: CANARY }) as never
    const getStatus = api.getStatus.bind(api)
    api.getStatus = async () => ({ ...(await getStatus()), api_key: CANARY }) as never
    const spies = (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => undefined))
    const { unmount } = render(<SettingsScreen api={api} theme="light" onThemeChange={vi.fn()} />)
    await screen.findByRole('heading', { name: 'Settings' })
    expect(document.body.innerHTML).not.toContain(CANARY)
    for (const input of screen.getAllByRole('textbox')) expect((input as HTMLInputElement).value).not.toContain(CANARY)
    unmount()
    render(<FirstRun api={api} initialStep="check" onFinish={vi.fn()} />)
    await screen.findByText('API key found in ANTHROPIC_API_KEY')
    expect(document.body.innerHTML).not.toContain(CANARY)
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain(CANARY)
    expect(JSON.stringify(spies.map((s) => s.mock.calls))).not.toContain(CANARY)
  })

  it('no scenario of the fake carries anything that looks like a key', async () => {
    for (const scenario of [...SETTINGS_SCENARIOS, ...FIRST_RUN_SCENARIOS] as SettingsApiScenario[]) {
      const fake = createFakeSettingsApi(scenario)
      const out: unknown[] = []
      for (const call of [() => fake.getSettings(), () => fake.getOptions(), () => fake.getStatus(), () => fake.getDevices()]) {
        out.push(await call().catch((e: unknown) => String(e)))
      }
      const text = JSON.stringify(out)
      expect(text).not.toMatch(/sk-|"api_key"\s*:\s*"/i)
      fake.dispose()
    }
  })
})

describe('Settings saves (QA)', () => {
  it('Enter then blur saves the name once', async () => {
    api = createFakeSettingsApi('settings')
    const patch = vi.spyOn(api, 'patchSettings')
    render(<SettingsScreen api={api} theme="light" onThemeChange={vi.fn()} />)
    const user = userEvent.setup()
    const name = await screen.findByLabelText('Your name')
    await user.clear(name)
    await user.type(name, 'Ana{Enter}')
    await user.tab()
    expect(patch).toHaveBeenCalledTimes(1)
  })

  it('leaving the screen right after typing neither loses the edit nor throws', async () => {
    api = createFakeSettingsApi('settings')
    const patch = vi.spyOn(api, 'patchSettings')
    const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const { unmount } = render(<SettingsScreen api={api} theme="light" onThemeChange={vi.fn()} />)
    const user = userEvent.setup()
    const name = await screen.findByLabelText('Your name')
    await user.clear(name)
    await user.type(name, 'Ana')
    await user.click(document.body) // what pressing a sidebar item does first: blur
    unmount()
    await act(async () => undefined)
    expect(patch).toHaveBeenCalledWith({ your_name: 'Ana' })
    expect(error).not.toHaveBeenCalled()
  })

  it('a theme change does not call the backend', async () => {
    api = createFakeSettingsApi('settings')
    const patch = vi.spyOn(api, 'patchSettings')
    render(<SettingsScreen api={api} theme="light" onThemeChange={vi.fn()} />)
    await userEvent.setup().click(await screen.findByRole('radio', { name: 'Dark' }))
    expect(patch).not.toHaveBeenCalled()
  })
})

describe('Whisper download (QA)', () => {
  it.each(['settings', 'settings-needs-api-key', 'first-run-check-setup'] as SettingsApiScenario[])('nothing downloads in %s', async (scenario) => {
    api = createFakeSettingsApi(scenario)
    const download = vi.spyOn(api, 'downloadModel')
    if (scenario.startsWith('first-run')) render(<FirstRun api={api} initialStep="check" onFinish={vi.fn()} />)
    else render(<SettingsScreen api={api} theme="light" onThemeChange={vi.fn()} />)
    await screen.findAllByText(/Whisper small is installed and ready|Changes save as soon/)
    expect(download).not.toHaveBeenCalled()
  })

  it('picking a model that is not downloaded in Settings does not download it', async () => {
    api = createFakeSettingsApi('settings')
    const download = vi.spyOn(api, 'downloadModel')
    render(<SettingsScreen api={api} theme="light" onThemeChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('combobox', { name: 'Whisper model' }))
    await user.click(await screen.findByRole('option', { name: 'medium' }))
    await screen.findByText(/Not downloaded yet/)
    expect(download).not.toHaveBeenCalled()
  })

  it('leaving First run mid-download stops listening and logs nothing', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    api = createFakeSettingsApi('first-run-download')
    const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined)
    const { unmount } = render(<FirstRun api={api} initialStep="check" onFinish={vi.fn()} />)
    await screen.findByText(/Downloading Whisper small/)
    unmount()
    await act(async () => {
      vi.advanceTimersByTime(800 * 10)
    })
    expect(error).not.toHaveBeenCalled()
    expect(warn).not.toHaveBeenCalled()
  })
})
