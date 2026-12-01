import type { Job } from '../processing-types'
import type { MeetingListItem } from '../meetings-types'
import type { SettingsApi } from '../settings-api'
import type { ModelDownload, ModelDownloadEvent, Settings, SettingsOptions, SettingsPatch } from '../settings-types'
import type { Devices, Status } from '../types'
import { seg, type Http } from './client'
import type { EventStream } from './events'
import { pick } from './record'

const SETTINGS_FIELDS = ['your_name', 'whisper_model', 'language', 'claude_model', 'output_folder', 'api_key_set'] as const
const PATCH_FIELDS = ['your_name', 'whisper_model', 'language', 'claude_model', 'output_folder'] as const

/** Copies only the six `Settings` fields, so a stray backend field never reaches state, logs or storage. */
export const toSettings = (raw: Settings): Settings => pick(raw, SETTINGS_FIELDS) as Settings

export const toPatch = (patch: SettingsPatch): SettingsPatch => pick(patch, PATCH_FIELDS)

export function createSettingsApi(http: Http, stream: EventStream): SettingsApi {
  return {
    getSettings: async () => toSettings(await http.json<Settings>('GET', '/settings')),
    patchSettings: async (patch) => toSettings(await http.json<Settings>('PATCH', '/settings', toPatch(patch))),
    getOptions: () => http.json<SettingsOptions>('GET', '/settings/options'),
    getStatus: () => http.json<Status>('GET', '/status'),
    getDevices: () => http.json<Devices>('GET', '/devices'),
    newestWaitingTitle: async () => (await http.json<{ items: MeetingListItem[] }>('GET', '/meetings?status=transcript_ready')).items[0]?.title ?? null,
    downloadModel: (name) => http.json<ModelDownload>('POST', `/models/whisper/${seg(name)}/download`),
    getJob: (id) => http.json<Job>('GET', `/jobs/${seg(id)}`),
    subscribeDownloads: (listener) =>
      stream.subscribe((event) => {
        if ((event.type === 'job.progress' || event.type === 'job.done' || event.type === 'job.failed') && event.data.kind === 'model_download') listener(event as ModelDownloadEvent)
      })
  }
}
