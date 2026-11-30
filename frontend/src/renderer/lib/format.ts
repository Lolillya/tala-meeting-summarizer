const pad = (n: number): string => String(n).padStart(2, '0')

/** The live recording timer: always h:mm:ss, two digits per part ("00:14:32"). */
export function formatTimer(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds))
  return `${pad(Math.floor(s / 3600))}:${pad(Math.floor((s % 3600) / 60))}:${pad(s % 60)}`
}

/** A position in a meeting: mm:ss, or h:mm:ss from one hour on. */
export function formatPosition(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds))
  const h = Math.floor(s / 3600)
  const rest = `${pad(Math.floor((s % 3600) / 60))}:${pad(s % 60)}`
  return h > 0 ? `${h}:${rest}` : rest
}

/** Local time of day, 24 hours ("15:30"). */
export function formatClock(iso: string): string {
  return new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
}

/** Free space in GB with one decimal ("1.2"). */
export function formatGb(bytes: number): string {
  return (bytes / 1024 ** 3).toFixed(1)
}

/** A length in prose: "22 min", "1 h 12 min", "2 h". Under a minute it is "< 1 min". */
export function formatDuration(totalSeconds: number): string {
  const minutes = Math.round(totalSeconds / 60)
  if (minutes < 1) return '< 1 min'
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  if (h === 0) return `${minutes} min`
  return m === 0 ? `${h} h` : `${h} h ${m} min`
}

/** "Today, 15:30" for today, otherwise "Thu 26 Nov, 16:00" (with the year when it isn't this year). */
export function formatMeetingDate(iso: string, now: Date = new Date()): string {
  const d = new Date(iso)
  const time = formatClock(iso)
  if (d.toDateString() === now.toDateString()) return `Today, ${time}`
  const day = d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) })
  return `${day.replace(',', '')}, ${time}`
}

/** The Monday (local, 00:00) of the week that contains `now`. */
export function startOfWeek(now: Date = new Date()): Date {
  const d = new Date(now)
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7))
  return d
}

/** "1,812 words" (and "1 word"). */
export function formatWords(count: number): string {
  return `${count.toLocaleString('en-US')} ${count === 1 ? 'word' : 'words'}`
}

/** "Today 15:30–15:52" or "Thu 26 Nov 15:30–15:52": when a meeting ran. Only the start when the end is unknown. */
export function formatMeetingRange(startIso: string, endIso: string | null, now: Date = new Date()): string {
  const start = formatMeetingDate(startIso, now).replace(',', '')
  return endIso ? `${start}–${formatClock(endIso)}` : start
}

/**
 * Where a meeting's files are, shortened for the side panel: the folder that holds the meeting folder, from
 * "Documents" on when the path has one ("Documents\Meeting Notes").
 */
export function formatSavedTo(folderPath: string): string {
  const parts = folderPath.split('\\').filter(Boolean)
  const parent = parts.slice(0, -1)
  const documents = parent.findIndex((p) => p.toLowerCase() === 'documents')
  return (documents >= 0 ? parent.slice(documents) : parent.slice(-2)).join('\\')
}

/** A file size: "80.6 MB", "41 KB", "512 B". */
export function formatSize(bytes: number): string {
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
}

/** "Today 15:30–15:52" or "Tue 24 Nov 2026, 10:00–10:42": the meeting screen's heading line. Only the start when the end is unknown. */
export function formatMeetingHeading(startIso: string, endIso: string | null, now: Date = new Date()): string {
  const start = new Date(startIso)
  const clock = formatClock(startIso)
  const day =
    start.toDateString() === now.toDateString()
      ? `Today ${clock}`
      : `${start.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }).replace(',', '')}, ${clock}`
  return endIso ? `${day}–${formatClock(endIso)}` : day
}

/** "Thu 16:41", or "Today 16:41": when something happened, without the date. */
export function formatWeekdayTime(iso: string, now: Date = new Date()): string {
  const d = new Date(iso)
  const day = d.toDateString() === now.toDateString() ? 'Today' : d.toLocaleDateString('en-GB', { weekday: 'short' })
  return `${day} ${formatClock(iso)}`
}

/** A meeting folder from "Documents" on ("Documents\Meeting Notes\2026-11-24 1000 Weekly product sync"). */
export function formatFolder(folderPath: string): string {
  const parts = folderPath.split('\\').filter(Boolean)
  const documents = parts.findIndex((p) => p.toLowerCase() === 'documents')
  return (documents >= 0 ? parts.slice(documents) : parts.slice(-3)).join('\\')
}

/** "44%": a share of talk time, as a whole number. */
export function formatPercent(part: number, total: number): string {
  return total > 0 ? `${Math.round((part / total) * 100)}%` : '0%'
}

/** "1 person", "6 people". */
export function formatPeople(count: number): string {
  return `${count} ${count === 1 ? 'person' : 'people'}`
}
