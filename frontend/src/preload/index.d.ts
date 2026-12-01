import type { BackendState } from '../shared/backend-state'

declare global {
  interface Window {
    /** Present only inside Electron. */
    tala?: {
      openSettingsPage: (page: 'ms-settings:privacy-microphone' | 'ms-settings:sound') => Promise<void>
      setTheme: (theme: 'light' | 'dark' | 'system') => Promise<void>
      devResize: (width: number, height: number) => Promise<void>
      /** The local backend: starting, ready (base URL and session token), failed, or off (dev/test switch). */
      backend: () => Promise<BackendState>
      /** Calls `cb` on every change. Returns the unsubscribe function. */
      onBackendState: (cb: (state: BackendState) => void) => () => void
      retryBackend: () => Promise<void>
      quit: () => Promise<void>
      /** Main fetches the file, shows the Save dialog and writes it. The saved file's name, or `null` if the user cancelled. */
      exportMeeting: (meetingId: string, format: 'md' | 'docx' | 'txt') => Promise<{ file_name: string } | null>
      /** The summary as a PDF (light theme, no app chrome). Same answer as `exportMeeting`. */
      exportPdf: (meetingId: string) => Promise<{ file_name: string } | null>
      /** Main reads the folder from the backend and opens it, only when it is an existing drive-letter folder. */
      openFolder: (meetingId: string) => Promise<void>
      /** Windows' folder picker: the chosen folder, or `null` if the user cancelled. */
      pickFolder: () => Promise<string | null>
      /** A desktop notification, shown only when Tala's window isn't focused. */
      notify: (kind: 'transcript' | 'summary', meetingId: string) => Promise<void>
      /** Calls `cb` with the meeting id when the user clicks a notification. Returns the unsubscribe function. */
      onOpenMeeting: (cb: (meetingId: string) => void) => () => void
    }
  }
}
