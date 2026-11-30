import { formatFolder, formatGb, formatMeetingHeading, formatPeople, formatPercent, formatPosition, formatSize, formatTimer, formatWeekdayTime } from './format'

describe('format', () => {
  it('shows the live timer as h:mm:ss with two digits per part', () => {
    expect(formatTimer(872)).toBe('00:14:32')
    expect(formatTimer(3725)).toBe('01:02:05')
    expect(formatTimer(-4)).toBe('00:00:00')
  })

  it('shows positions as mm:ss, and h:mm:ss from one hour', () => {
    expect(formatPosition(300)).toBe('05:00')
    expect(formatPosition(3725)).toBe('1:02:05')
  })

  it('shows free space in GB with one decimal', () => {
    expect(formatGb(1.2 * 1024 ** 3)).toBe('1.2')
  })
})

describe('the Meeting screen formats', () => {
  it('formats file sizes the way the design does', () => {
    expect(formatSize(84_512_345)).toBe('80.6 MB')
    expect(formatSize(41_984)).toBe('41 KB')
    expect(formatSize(6_144)).toBe('6 KB')
    expect(formatSize(512)).toBe('512 B')
  })

  it('writes the heading line with the year, and Today for today', () => {
    const now = new Date(2026, 10, 30, 12, 0)
    expect(formatMeetingHeading(new Date(2026, 10, 24, 10, 0).toISOString(), new Date(2026, 10, 24, 10, 42).toISOString(), now)).toBe('Tue 24 Nov 2026, 10:00–10:42')
    expect(formatMeetingHeading(new Date(2026, 10, 30, 9, 5).toISOString(), null, now)).toBe('Today 09:05')
  })

  it('writes a time without the date, a folder from Documents on, and shares as whole percents', () => {
    const now = new Date(2026, 10, 30, 12, 0)
    expect(formatWeekdayTime(new Date(2026, 10, 26, 16, 41).toISOString(), now)).toBe('Thu 16:41')
    expect(formatFolder('C:\\Users\\maria\\Documents\\Meeting Notes\\2026-11-24 1000 Weekly product sync')).toBe('Documents\\Meeting Notes\\2026-11-24 1000 Weekly product sync')
    expect(formatPercent(1113, 2530)).toBe('44%')
    expect(formatPercent(0, 0)).toBe('0%')
    expect(formatPeople(1)).toBe('1 person')
    expect(formatPeople(6)).toBe('6 people')
  })
})
