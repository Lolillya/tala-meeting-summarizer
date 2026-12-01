import { contextBridge, ipcRenderer } from 'electron'
import type { BackendState } from '../shared/backend-state'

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
  quit: (): Promise<void> => ipcRenderer.invoke('tala:quit')
})
