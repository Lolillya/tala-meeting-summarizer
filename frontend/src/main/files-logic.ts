import { basename } from 'node:path'

// Pure pieces of the file and folder features (docs/architecture.md section 1.1). No Electron here, so they test alone.

/** A message that is safe to show the user: no paths, no stack traces. */
export class UserError extends Error {}

/** The renderer sent something the handler doesn't accept. Never shown: the user gets the generic message. */
export class InputError extends Error {}

export const EXPORT_FORMATS = ['md', 'docx', 'txt'] as const
export type ExportFormat = (typeof EXPORT_FORMATS)[number]
export type NotifyKind = 'transcript' | 'summary'

/** Contract section 3: `mtg_` and 32 hex digits. */
const MEETING_ID = /^mtg_[0-9a-f]{32}$/

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)

/** The argument must be an object with exactly these keys: a smuggled `path` is refused, not ignored. */
function exact(arg: unknown, keys: readonly string[]): Record<string, unknown> {
  if (!isRecord(arg)) throw new InputError('expected an object')
  const got = Object.keys(arg)
  if (got.length !== keys.length || !keys.every((k) => got.includes(k))) throw new InputError('unexpected fields')
  return arg
}

function meetingId(v: unknown): string {
  if (typeof v !== 'string' || !MEETING_ID.test(v)) throw new InputError('bad meeting id')
  return v
}

export const parseMeetingArg = (arg: unknown): string => meetingId(exact(arg, ['meetingId'])['meetingId'])

export function parseExportArg(arg: unknown): { meetingId: string; format: ExportFormat } {
  const o = exact(arg, ['meetingId', 'format'])
  const format = o['format']
  if (typeof format !== 'string' || !(EXPORT_FORMATS as readonly string[]).includes(format)) throw new InputError('bad format')
  return { meetingId: meetingId(o['meetingId']), format: format as ExportFormat }
}

export function parseNotifyArg(arg: unknown): { kind: NotifyKind; meetingId: string } {
  const o = exact(arg, ['kind', 'meetingId'])
  if (o['kind'] !== 'transcript' && o['kind'] !== 'summary') throw new InputError('bad kind')
  return { kind: o['kind'], meetingId: meetingId(o['meetingId']) }
}

/** Only a drive-letter path (`C:\x`, `D:/x`). UNC (`\\host\x`) and device (`\\?\`, `\\.\`) paths never match. */
export const isDriveLetterPath = (p: unknown): p is string => typeof p === 'string' && /^[A-Za-z]:[\\/]/.test(p)

// Same set as the backend's storage.py: Windows device names, checked on the part before the first dot (`NUL.txt` is refused too).
const RESERVED = /^(con|prn|aux|nul|conin\$|conout\$|com[1-9¹²³]|lpt[1-9¹²³])$/i

/** One safe Windows file name with the extension `ext`: only the last path part, nothing Windows refuses. */
export function safeFileName(name: string, ext: string, fallback: string): string {
  // eslint-disable-next-line no-control-regex -- control characters are exactly what Windows refuses in a name
  let stem = basename(name.replace(/\\/g, '/')).replace(/[\u0000-\u001f<>:"/\\|?*]/g, '')
  stem = stem.replace(new RegExp(`\\.${ext}$`, 'i'), '').replace(/[. ]+$/, '').replace(/^[.\s]+/, '')
  if (!stem || /^\.+$/.test(stem)) stem = fallback
  if (RESERVED.test((stem.split('.')[0] ?? '').trimEnd())) stem = `_${stem}`
  return `${stem.slice(0, 120).replace(/[. ]+$/, '')}.${ext}`
}

/** The file name in a `Content-Disposition` header: `filename*` (RFC 5987) first, then `filename`. Not yet cleaned. */
export function dispositionName(header: string | null): string | null {
  if (!header) return null
  const star = /filename\*\s*=\s*([^;]+)/i.exec(header)?.[1]?.trim()
  if (star) {
    const m = /^([\w-]+)'[^']*'(.*)$/.exec(star)
    if (m) {
      try {
        return decodeURIComponent(m[2] ?? '')
      } catch {
        // fall through to the plain name
      }
    }
  }
  const plain = /filename\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^;]+))/i.exec(header)
  const raw = plain?.[1] ?? plain?.[2]?.trim()
  return raw ? raw.replace(/\\(.)/g, '$1') : null
}

const pad = (n: number): string => String(n).padStart(2, '0')

/** "2026-11-24 1000 Weekly product sync.pdf", as the backend names the other formats (local time). */
export function pdfFileName(title: string, startedAt: string): string {
  const d = new Date(startedAt)
  const when = Number.isNaN(d.getTime()) ? '' : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}${pad(d.getMinutes())} `
  // Like the backend's safe_name: / \ | become -, and invisible direction marks go, so "1:1 w/ Sam" keeps its date.
  const clean = title.replace(/[/\\|]/g, '-').replace(/[\u200E\u200F\u202A-\u202E\u2066-\u2069]/g, '')
  return safeFileName(`${when}${clean}`, 'pdf', 'Meeting')
}

/** Notification text. Plain, in Tala's voice, with the meeting title and never any transcript text. */
export function notificationText(kind: NotifyKind, title: string | null): { title: string; body: string } {
  const name = title ? `“${title.length > 80 ? `${title.slice(0, 79)}…` : title}”` : 'your meeting'
  return kind === 'summary'
    ? { title: 'Summary ready', body: `Tala finished the summary for ${name}.` }
    : { title: 'Transcript ready', body: `Tala finished the transcript for ${name}. Generate the summary when you want it.` }
}
