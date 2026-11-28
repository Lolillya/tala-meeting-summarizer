import { contextBridge, ipcRenderer } from 'electron'

contextBridge.exposeInMainWorld('tala', {
  openSettingsPage: (page: string): Promise<void> => ipcRenderer.invoke('tala:open-settings-page', page),
  setTheme: (theme: string): Promise<void> => ipcRenderer.invoke('tala:set-theme', theme),
  devResize: (width: number, height: number): Promise<void> => ipcRenderer.invoke('tala:dev-resize', width, height)
})
