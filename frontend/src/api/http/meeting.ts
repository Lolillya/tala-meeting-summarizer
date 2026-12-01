import type { MeetingApi } from '../meeting-api'
import type { MeetingDetail, MeetingSettings, SavedExport, Transcript } from '../meeting-types'
import type { SummaryJob } from '../meetings-types'
import type { Settings, SettingsOptions } from '../settings-types'
import { createPlayback } from './audio'
import { seg, type Http } from './client'
import type { EventStream } from './events'
import { subscribeJobs } from './processing'
import { pick } from './record'

/** The name Generate summary will show: the options entry whose id is the chosen model. The raw id is never shown. */
export const modelLabel = (options: SettingsOptions, id: string): string => options.claude_models.find((m) => m.id === id)?.label ?? 'Claude'

export function createMeetingApi(http: Http, stream: EventStream, onShown: (id: string) => void = () => undefined): MeetingApi {
  return {
    getMeeting: (id) => {
      onShown(id) // The meeting on screen: a reconnect re-reads it (contract §5).
      return http.json<MeetingDetail>('GET', `/meetings/${seg(id)}`)
    },
    getTranscript: (id) => http.json<Transcript>('GET', `/meetings/${seg(id)}/transcript`),
    patchMeeting: (id, patch) => http.json<MeetingDetail>('PATCH', `/meetings/${seg(id)}`, pick(patch, ['title', 'attendees', 'notes'])),
    deleteMeeting: (id) => http.json<void>('DELETE', `/meetings/${seg(id)}`),
    // Only a press on Generate summary, Try again or Regenerate summary gets here (the screen's own guard).
    requestSummary: (id) => http.json<SummaryJob>('POST', `/meetings/${seg(id)}/summary`, {}),
    // Electron main does these (save dialog, printToPDF, shell.openPath). It gets a meeting id, never a path.
    exportMeeting: (id, choice) => (window.tala ? (choice === 'pdf' ? window.tala.exportPdf(id) : window.tala.exportMeeting(id, choice)) : Promise.reject(new Error('Export needs the Tala app'))),
    saveExportToFolder: (id) => http.json<SavedExport>('POST', `/meetings/${seg(id)}/export/save`),
    openFolder: (id) => (window.tala ? window.tala.openFolder(id) : Promise.reject(new Error('Open folder needs the Tala app'))),
    getSettings: async (): Promise<MeetingSettings> => {
      const [settings, options] = await Promise.all([http.json<Settings>('GET', '/settings'), http.json<SettingsOptions>('GET', '/settings/options')])
      return { your_name: settings.your_name, claude_model: settings.claude_model, claude_model_label: modelLabel(options, settings.claude_model) }
    },
    openPlayback: (id, durationS) => createPlayback((track) => http.audioUrl(id, track), durationS),
    subscribe: (listener) => subscribeJobs(stream, listener)
  }
}
