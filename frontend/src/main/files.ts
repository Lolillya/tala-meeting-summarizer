import { basename } from 'node:path'
import {
  dispositionName,
  isDriveLetterPath,
  notificationText,
  parseExportArg,
  parseMeetingArg,
  parseNotifyArg,
  pdfFileName,
  safeFileName,
  UserError
} from './files-logic'

/** What a handler answers. The preload turns `ok: false` into a rejected promise with `message`. */
export type Result<T> = { ok: true; value: T } | { ok: false; message: string }

export interface FilesDeps {
  /** The running backend, or null when there is none. */
  connection: () => { baseUrl: string; token: string } | null
  fetchFn: typeof fetch
  /** The Save dialog. Returns the chosen path, or null when the user cancels. */
  showSave: (options: { defaultName: string; format: string }) => Promise<string | null>
  /** The folder picker. Returns the chosen folder, or null when the user cancels. */
  showOpenFolder: () => Promise<string | null>
  writeFile: (path: string, data: Uint8Array) => Promise<void>
  isDirectory: (path: string) => Promise<boolean>
  /** `shell.openPath`: an empty string means it worked. */
  openPath: (path: string) => Promise<string>
  /** The summary as a PDF, from a hidden light-theme page. */
  renderPdf: (meetingId: string) => Promise<Uint8Array>
  isWindowFocused: () => boolean
  /** Shows a notification. `onClick` runs when the user clicks it. */
  showNotification: (text: { title: string; body: string }, onClick: () => void) => void
  focusMeeting: (meetingId: string) => void
}

const GENERIC = "Tala couldn't do that. Try again."
const OFFLINE = "Tala isn't responding. Close Tala and open it again."

/** Runs a handler and turns every failure into a message that is safe to show. */
async function run<T>(work: () => Promise<T>): Promise<Result<T>> {
  try {
    return { ok: true, value: await work() }
  } catch (error) {
    return { ok: false, message: error instanceof UserError ? error.message : GENERIC }
  }
}

/** Wraps an IPC handler: a sender that isn't the app's own page gets the generic message and the handler never runs. */
export function guard<A, T>(fromApp: boolean, handler: (arg: A) => Promise<Result<T>>, arg: A): Promise<Result<T>> {
  return fromApp ? handler(arg) : Promise.resolve({ ok: false, message: GENERIC })
}

export function createFileHandlers(deps: FilesDeps) {
  async function get(path: string): Promise<Response> {
    const conn = deps.connection()
    if (!conn) throw new UserError(OFFLINE)
    let res: Response
    try {
      res = await deps.fetchFn(`${conn.baseUrl}/api/v1${path}`, { headers: { Authorization: `Bearer ${conn.token}` }, signal: AbortSignal.timeout(30_000) })
    } catch {
      throw new UserError(OFFLINE)
    }
    if (!res.ok) {
      // Contract section 2: the backend's own message is plain. Anything else gets the generic one.
      let message = GENERIC
      try {
        const body = (await res.json()) as { error?: { message?: unknown } }
        if (typeof body.error?.message === 'string') message = body.error.message
      } catch {
        // not JSON
      }
      throw new UserError(message)
    }
    return res
  }

  async function meeting(id: string): Promise<{ title: string; started_at: string; folder_path: unknown; has_summary: boolean }> {
    const body = (await (await get(`/meetings/${id}`)).json()) as Record<string, unknown>
    return {
      title: typeof body['title'] === 'string' ? body['title'] : 'Meeting',
      started_at: typeof body['started_at'] === 'string' ? body['started_at'] : '',
      folder_path: body['folder_path'],
      has_summary: body['has_summary'] === true
    }
  }

  /** Asks where to save, then writes. The chosen path stays here: only the file name goes back. */
  async function save(defaultName: string, format: string, bytes: () => Promise<Uint8Array>): Promise<{ file_name: string } | null> {
    const target = await deps.showSave({ defaultName, format })
    if (!target) return null
    const data = await bytes()
    try {
      await deps.writeFile(target, data)
    } catch {
      throw new UserError("Tala couldn't save the file there. Pick another folder, or free up some space.")
    }
    return { file_name: basename(target) }
  }

  return {
    exportMeeting: (arg: unknown) =>
      run(async () => {
        const { meetingId, format } = parseExportArg(arg)
        // Fetch first: a missing summary is an error before the dialog opens, and a cancel never leaves a half file.
        const res = await get(`/meetings/${meetingId}/export?format=${format}`)
        const name = safeFileName(dispositionName(res.headers.get('Content-Disposition')) ?? '', format, 'Meeting')
        const bytes = new Uint8Array(await res.arrayBuffer())
        return save(name, format, async () => bytes)
      }),

    exportPdf: (arg: unknown) =>
      run(async () => {
        const id = parseMeetingArg(arg)
        const m = await meeting(id)
        if (!m.has_summary) throw new UserError('This meeting has no summary yet. Generate the summary, then export it.')
        return save(pdfFileName(m.title, m.started_at), 'pdf', async () => {
          try {
            return await deps.renderPdf(id)
          } catch (error) {
            throw error instanceof UserError ? error : new UserError("Tala couldn't make the PDF. Try again.")
          }
        })
      }),

    openFolder: (arg: unknown) =>
      run(async () => {
        const id = parseMeetingArg(arg)
        const folder = (await meeting(id)).folder_path
        // The shape is checked before any filesystem call: Windows would try to sign in to a \\host path.
        if (!isDriveLetterPath(folder) || !(await deps.isDirectory(folder))) throw new UserError("Tala can't find this meeting's folder. It may have been moved or deleted.")
        if (await deps.openPath(folder)) throw new UserError("Tala couldn't open the folder. Open it from File Explorer instead.")
      }),

    /** Returns exactly what the dialog gave, or null. The backend validates it when the renderer saves it. */
    pickFolder: () => run(() => deps.showOpenFolder()),

    notify: (arg: unknown) =>
      run(async () => {
        const { kind, meetingId } = parseNotifyArg(arg)
        if (deps.isWindowFocused()) return
        const title = await meeting(meetingId).then((m) => m.title, () => null)
        deps.showNotification(notificationText(kind, title), () => deps.focusMeeting(meetingId))
      })
  }
}

export type FileHandlers = ReturnType<typeof createFileHandlers>
