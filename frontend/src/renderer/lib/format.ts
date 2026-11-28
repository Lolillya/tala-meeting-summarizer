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
