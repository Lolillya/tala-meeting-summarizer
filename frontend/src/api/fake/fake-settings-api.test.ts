import { ApiError, createFakeSettingsApi, type FakeSettingsApi, type ModelDownloadEvent, type SettingsApiScenario } from '@api'

let api: FakeSettingsApi
const make = (scenario?: SettingsApiScenario): FakeSettingsApi => (api = createFakeSettingsApi(scenario))

afterEach(() => {
  api.dispose()
  vi.useRealTimers()
})

async function fieldsOf(promise: Promise<unknown>): Promise<Record<string, string>> {
  const error = await promise.then(
    () => null,
    (e: unknown) => e
  )
  expect(error).toBeInstanceOf(ApiError)
  return (error as ApiError).details['fields'] as Record<string, string>
}

describe('fake settings API: settings', () => {
  it('returns the contract example and saves a patch', async () => {
    make()
    expect(await api.getSettings()).toEqual({
      your_name: 'Maria Santos',
      whisper_model: 'small',
      language: null,
      claude_model: 'claude-sonnet-5-5',
      output_folder: 'C:\\Users\\maria\\Documents\\Meeting Notes',
      api_key_set: true
    })
    const next = await api.patchSettings({ your_name: '  Ana  ', language: 'tl' })
    expect(next.your_name).toBe('Ana')
    expect(next.language).toBe('tl')
    expect((await api.getSettings()).your_name).toBe('Ana')
  })

  it('refuses a bad name, folder, model and language with the reason per field', async () => {
    make()
    expect(await fieldsOf(api.patchSettings({ your_name: '   ' }))).toEqual({ your_name: 'Enter a name between 1 and 60 characters.' })
    expect(await fieldsOf(api.patchSettings({ your_name: 'x'.repeat(61) }))).toHaveProperty('your_name')
    expect(await fieldsOf(api.patchSettings({ output_folder: 'Documents' }))).toEqual({ output_folder: "Tala needs a full folder path, like C:\\Users\\you\\Documents." })
    expect(await fieldsOf(api.patchSettings({ whisper_model: 'huge' }))).toHaveProperty('whisper_model')
    expect(await fieldsOf(api.patchSettings({ claude_model: 'gpt' }))).toHaveProperty('claude_model')
    expect(await fieldsOf(api.patchSettings({ language: 'xx' }))).toHaveProperty('language')
    // Nothing was saved by the refused ones.
    expect((await api.getSettings()).your_name).toBe('Maria Santos')
  })

  it('has no way to set the API key: it is reported, never held', async () => {
    make('settings-needs-api-key')
    const settings = await api.getSettings()
    expect(settings.api_key_set).toBe(false)
    expect(Object.keys(settings)).not.toContain('api_key')
    expect(await api.newestWaitingTitle()).toBe('Budget check-in')
    expect((await api.getStatus()).api_key_set).toBe(false)
  })

  it('save-failed refuses every patch with FILE_IN_USE and offline throws a network error', async () => {
    make('settings-save-failed')
    await expect(api.patchSettings({ your_name: 'Ana' })).rejects.toMatchObject({ code: 'FILE_IN_USE' })
    make('settings-offline')
    await expect(api.getSettings()).rejects.toBeInstanceOf(TypeError)
    await expect(api.getStatus()).rejects.toBeInstanceOf(TypeError)
  })

  it('lists the contract options and marks which Whisper models are ready', async () => {
    make()
    const options = await api.getOptions()
    expect(options.claude_models).toEqual([{ id: 'claude-sonnet-5-5', label: 'Claude Sonnet 5.5' }])
    expect(options.whisper_models.find((m) => m.name === 'small')).toEqual({ name: 'small', size_mb: 484, recommended: true, ready: true })
    expect(options.whisper_models.find((m) => m.name === 'medium')?.ready).toBe(false)
  })
})

describe('fake settings API: model download', () => {
  it('says nothing to download for a model that is ready, and 404 for an unknown one', async () => {
    make()
    expect(await api.downloadModel('small')).toEqual({ job_id: null })
    await expect(api.downloadModel('nope')).rejects.toMatchObject({ code: 'NOT_FOUND' })
  })

  it('holds at 45% in the downloading frame and gives the same job again', async () => {
    make('first-run-check-setup-downloading')
    expect((await api.getStatus()).whisper_model_ready).toBe(false)
    const { job_id } = await api.downloadModel('small')
    expect(job_id).not.toBeNull()
    expect(await api.downloadModel('small')).toEqual({ job_id })
    expect(await api.getJob(job_id as string)).toMatchObject({ kind: 'model_download', state: 'running', percent: 45, whisper_model: 'small', meeting_id: null })
  })

  it('moves to 100% and then the model is ready', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    make('first-run-download')
    const events: ModelDownloadEvent[] = []
    api.subscribeDownloads((e) => events.push(e))
    await api.downloadModel('small')
    vi.advanceTimersByTime(800 * 7)
    const progress = events.filter((e) => e.type === 'job.progress').map((e) => e.data.percent)
    expect(progress).toEqual([15, 30, 45, 60, 75, 90])
    expect(events.at(-1)?.type).toBe('job.done')
    expect((await api.getStatus()).whisper_model_ready).toBe(true)
  })

  it('fails with MODEL_DOWNLOAD_FAILED and starts again on retry', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    make('first-run-download-failed')
    const events: ModelDownloadEvent[] = []
    api.subscribeDownloads((e) => events.push(e))
    await api.downloadModel('small')
    vi.advanceTimersByTime(800 * 3)
    const failed = events.find((e) => e.type === 'job.failed')
    expect(failed?.type === 'job.failed' && failed.data.error.code).toBe('MODEL_DOWNLOAD_FAILED')
    expect((await api.getStatus()).whisper_model_ready).toBe(false)
    const again = await api.downloadModel('small')
    expect(again.job_id).not.toBeNull()
    expect(await api.getJob(again.job_id as string)).toMatchObject({ state: 'running', percent: 0 })
  })
})
