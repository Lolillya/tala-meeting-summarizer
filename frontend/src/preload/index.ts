import { contextBridge, ipcRenderer } from 'electron'
import type { BackendState } from '../shared/backend-state'

type Result<T> = { ok: true; value: T } | { ok: false; message: string }

/** Main answers with a result, so an error reaches the screen as a plain message and not as Electron's "Error invoking remote method". */
async function call<T>(channel: string, arg?: unknown): Promise<T> {
  const result = (await ipcRenderer.invoke(channel, arg)) as Result<T> | undefined
  if (!result) throw new Error("Tala couldn't do that. Try again.")
  if (!result.ok) throw new Error(result.message)
  return result.value
}

contextBridge.exposeInMainWorld('tala', {
  openSettingsPage: (page: string): Promise<void> => ipcRenderer.invoke('tala:open-settings-page', page),
  setTheme: (theme: string): Promise<void> => ipcRenderer.invoke('tala:set-theme', theme),
  devResize: (width: number, height: number): Promise<void> => ipcRenderer.invoke('tala:dev-resize', width, height),
  backend: (): Promise<BackendState> => ipcRenderer.invoke('tala:backend'),
  onBackendState: (cb: (state: BackendState) => void): (() => void) => {
    const listener = (_e: unknown, state: BackendState): void => cb(state)
    ipcRenderer.on('tala:backend-state', listener)
    return () => void ipcRenderer.removeListener('tala:backend-state', listener)
  },
  retryBackend: (): Promise<void> => ipcRenderer.invoke('tala:backend-retry'),
  quit: (): Promise<void> => ipcRenderer.invoke('tala:quit'),
  // Files and folders: only a meeting id goes to main, never a path.
  exportMeeting: (meetingId: string, format: string): Promise<{ file_name: string } | null> => call('tala:export', { meetingId, format }),
  exportPdf: (meetingId: string): Promise<{ file_name: string } | null> => call('tala:export-pdf', { meetingId }),
  openFolder: (meetingId: string): Promise<void> => call('tala:open-folder', { meetingId }),
  pickFolder: (): Promise<string | null> => call('tala:pick-folder'),
  notify: (kind: string, meetingId: string): Promise<void> => call('tala:notify', { kind, meetingId }),
  onOpenMeeting: (cb: (meetingId: string) => void): (() => void) => {
    const listener = (_e: unknown, id: unknown): void => {
      if (typeof id === 'string') cb(id)
    }
    ipcRenderer.on('tala:open-meeting', listener)
    return () => void ipcRenderer.removeListener('tala:open-meeting', listener)
  }
})
