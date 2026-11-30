import type { SettingsApi } from '../settings-api'
import type { SettingsApiScenario } from '../settings-scenarios'
import type { Job } from '../processing-types'
import type { ModelDownloadEvent, Settings, SettingsOptions, SettingsPatch } from '../settings-types'
import { ApiError, type Devices, type Status } from '../types'

const TICK_MS = 800
const STEP_PERCENT = 15
const HELD_PERCENT = 45
const JOB_ID = `job_${'0'.repeat(31)}3`

// The example values of docs/api-contract.md §4 (Settings options).
const OPTIONS: SettingsOptions = {
  whisper_models: [
    { name: 'tiny', size_mb: 75, recommended: false, ready: false },
    { name: 'base', size_mb: 145, recommended: false, ready: true },
    { name: 'small', size_mb: 484, recommended: true, ready: true },
    { name: 'medium', size_mb: 1530, recommended: false, ready: false },
    { name: 'large-v3', size_mb: 3090, recommended: false, ready: false },
    { name: 'large-v3-turbo', size_mb: 1620, recommended: false, ready: false }
  ],
  claude_models: [{ id: 'claude-sonnet-5-5', label: 'Claude Sonnet 5.5' }],
  languages: [
    { code: null, label: 'Detect automatically' },
    { code: 'en', label: 'English' },
    { code: 'tl', label: 'Tagalog' }
  ]
}

const apiError = (status: number, code: string, message: string, details: Record<string, unknown> = {}): ApiError => new ApiError(status, { code, message, details })

const DOWNLOADING = new Set<SettingsApiScenario>(['first-run-check-setup-downloading', 'first-run-download', 'first-run-download-failed'])

export type FakeSettingsApi = SettingsApi & { dispose: () => void }

/** An in-memory SettingsApi. Nothing here reads or holds an API key: the fake only says whether one is set. */
export function createFakeSettingsApi(scenario: SettingsApiScenario = 'settings'): FakeSettingsApi {
  const offline = scenario === 'settings-offline' || scenario === 'first-run-offline'
  const keySet = scenario !== 'settings-needs-api-key' && scenario !== 'first-run-needs-attention'
  const options: SettingsOptions = structuredClone(OPTIONS)
  if (DOWNLOADING.has(scenario)) {
    for (const m of options.whisper_models) if (m.name === 'small') m.ready = false
  }
  let settings: Settings = {
    your_name: 'Maria Santos',
    whisper_model: 'small',
    language: null,
    claude_model: 'claude-sonnet-5-5',
    output_folder: 'C:\\Users\\maria\\Documents\\Meeting Notes',
    api_key_set: keySet
  }
  const devices: Devices =
    scenario === 'first-run-needs-attention'
      ? { microphone: { state: 'blocked', name: null }, computer_audio: { state: 'not_found', name: null } }
      : { microphone: { state: 'ok', name: 'Microphone Array (Realtek)' }, computer_audio: { state: 'ok', name: 'Speakers (Realtek)' } }

  let job: Job | null = null
  let timer: ReturnType<typeof setInterval> | undefined
  const listeners = new Set<(event: ModelDownloadEvent) => void>()
  const emit = (event: ModelDownloadEvent): void => listeners.forEach((l) => l(event))
  const guard = (): void => {
    // A backend that isn't running looks like a failed network call, not an error body.
    if (offline) throw new TypeError('Failed to fetch')
  }

  function startJob(name: string): Job {
    const now = new Date().toISOString()
    const started: Job = {
      id: JOB_ID,
      kind: 'model_download',
      meeting_id: null,
      state: 'running',
      stage: 'downloading_model',
      percent: scenario === 'first-run-check-setup-downloading' ? HELD_PERCENT : 0,
      tracks: null,
      whisper_model: name,
      message: null,
      error: null,
      created_at: now,
      started_at: now,
      finished_at: null
    }
    job = started
    // The design frame holds at 45% so it can be looked at.
    if (scenario === 'first-run-check-setup-downloading') return started
    timer = setInterval(() => {
      const current = job
      if (!current || current.state !== 'running') return
      const percent = Math.min(100, (current.percent ?? 0) + STEP_PERCENT)
      if (scenario === 'first-run-download-failed' && percent >= HELD_PERCENT) {
        clearInterval(timer)
        const error = { code: 'MODEL_DOWNLOAD_FAILED', message: "Tala couldn't download the Whisper model. Check your internet connection, then try again.", details: { whisper_model: name } }
        job = { ...current, state: 'failed', percent: HELD_PERCENT, error, finished_at: new Date().toISOString() }
        emit({ type: 'job.failed', data: { job_id: current.id, kind: 'model_download', meeting_id: null, error } })
        return
      }
      if (percent >= 100) {
        clearInterval(timer)
        for (const m of options.whisper_models) if (m.name === name) m.ready = true
        job = { ...current, state: 'done', percent: 100, finished_at: new Date().toISOString() }
        emit({ type: 'job.done', data: { job_id: current.id, kind: 'model_download', meeting_id: null, status: null } })
        return
      }
      job = { ...current, percent }
      emit({ type: 'job.progress', data: job })
    }, TICK_MS)
    return started
  }

  return {
    async getSettings() {
      guard()
      return { ...settings }
    },

    async patchSettings(patch: SettingsPatch) {
      guard()
      if (scenario === 'settings-save-failed') {
        throw apiError(409, 'FILE_IN_USE', "Another program has Tala's settings file open, so Tala can't save. Close it, then try again.")
      }
      const fields: Record<string, string> = {}
      if (patch.your_name !== undefined) {
        const name = patch.your_name.trim()
        if (name.length < 1 || name.length > 60) fields['your_name'] = 'Enter a name between 1 and 60 characters.'
      }
      if (patch.output_folder !== undefined && !/^[A-Za-z]:\\/.test(patch.output_folder.trim())) {
        fields['output_folder'] = "Tala needs a full folder path, like C:\\Users\\you\\Documents."
      }
      if (patch.whisper_model !== undefined && !options.whisper_models.some((m) => m.name === patch.whisper_model)) fields['whisper_model'] = 'Pick one of the models in the list.'
      if (patch.claude_model !== undefined && !options.claude_models.some((m) => m.id === patch.claude_model)) fields['claude_model'] = 'Pick one of the models in the list.'
      if (patch.language !== undefined && patch.language !== null && !options.languages.some((l) => l.code === patch.language)) fields['language'] = 'Pick one of the languages in the list.'
      if (Object.keys(fields).length > 0) throw apiError(422, 'VALIDATION_ERROR', 'Some settings need another look.', { fields })
      settings = {
        ...settings,
        ...patch,
        ...(patch.your_name !== undefined ? { your_name: patch.your_name.trim() } : {}),
        ...(patch.output_folder !== undefined ? { output_folder: patch.output_folder.trim() } : {})
      }
      return { ...settings }
    },

    async getOptions() {
      guard()
      return structuredClone(options)
    },

    async getStatus(): Promise<Status> {
      guard()
      const ready = options.whisper_models.find((m) => m.name === settings.whisper_model)?.ready ?? false
      return { api_key_set: keySet, whisper_model: settings.whisper_model, whisper_model_ready: ready, recording: false, soundcheck: false }
    },

    async getDevices() {
      guard()
      return structuredClone(devices)
    },

    async newestWaitingTitle() {
      guard()
      return scenario === 'settings-needs-api-key' ? 'Budget check-in' : null
    },

    async downloadModel(name: string) {
      guard()
      const model = options.whisper_models.find((m) => m.name === name)
      if (!model) throw apiError(404, 'NOT_FOUND', "Tala doesn't know that Whisper model.")
      if (model.ready) return { job_id: null }
      // A model that is already downloading gives back the same job.
      if (job?.state === 'running') return { job_id: job.id }
      return { job_id: startJob(name).id }
    },

    async getJob(id: string) {
      guard()
      if (!job || job.id !== id) throw apiError(404, 'NOT_FOUND', "Tala can't find that job.")
      return { ...job }
    },

    subscribeDownloads(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },

    dispose() {
      clearInterval(timer)
      listeners.clear()
    }
  }
}
