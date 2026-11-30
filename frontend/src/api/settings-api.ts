import type { Job } from './processing-types'
import type { ModelDownload, ModelDownloadEvent, Settings, SettingsOptions, SettingsPatch } from './settings-types'
import type { Devices, Status } from './types'

/**
 * What Settings and First run need from the backend. The real client implements this together with the
 * other interfaces; screens import the interfaces only. Every method rejects with `ApiError` when the backend
 * answers with an error body, and with a plain `Error` when it can't be reached.
 */
export interface SettingsApi {
  /**
   * GET /settings. Phase 5: the real client copies only the six `Settings` fields out of the reply, so a stray
   * backend field can never reach state, logs or storage.
   */
  getSettings(): Promise<Settings>
  /** PATCH /settings: resolves with the full updated object. VALIDATION_ERROR carries `details.fields`. */
  patchSettings(patch: SettingsPatch): Promise<Settings>
  /** GET /settings/options */
  getOptions(): Promise<SettingsOptions>
  /** GET /status: `whisper_model_ready` and `api_key_set` for First run's Check setup. */
  getStatus(): Promise<Status>
  /** GET /devices: checks the Windows default devices each time. */
  getDevices(): Promise<Devices>
  /** The title of the newest meeting in `transcript_ready`: GET /meetings?status=transcript_ready, first item. `null` when none waits. */
  newestWaitingTitle(): Promise<string | null>
  /** POST /models/whisper/{name}/download */
  downloadModel(name: string): Promise<ModelDownload>
  /** GET /jobs/{id}: events aren't replayed, so a screen reads the job once it knows its id. */
  getJob(id: string): Promise<Job>
  /** The `job.*` events of GET /events for a model download. Returns the function that stops listening. */
  subscribeDownloads(listener: (event: ModelDownloadEvent) => void): () => void
}
