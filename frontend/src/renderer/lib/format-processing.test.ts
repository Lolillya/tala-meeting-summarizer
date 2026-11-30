import { formatMeetingRange, formatSavedTo, formatWords } from './format'

const NOW = new Date(2026, 10, 28, 18, 0)
const at = (day: number, time: string): string => {
  const [h, m] = time.split(':').map(Number)
  return new Date(2026, 10, day, h, m).toISOString()
}

describe('Processing formats', () => {
  it('counts words with a thousands separator, and one word singular', () => {
    expect(formatWords(1812)).toBe('1,812 words')
    expect(formatWords(1)).toBe('1 word')
    expect(formatWords(0)).toBe('0 words')
  })

  it('writes when a meeting ran: today by name, other days by date, only the start when the end is unknown', () => {
    expect(formatMeetingRange(at(28, '15:30'), at(28, '15:52'), NOW)).toBe('Today 15:30–15:52')
    expect(formatMeetingRange(at(26, '16:00'), at(26, '16:35'), NOW)).toBe('Thu 26 Nov 16:00–16:35')
    expect(formatMeetingRange(at(28, '15:30'), null, NOW)).toBe('Today 15:30')
  })

  it('shortens the save folder to the one that holds the meeting folder, from Documents on', () => {
    expect(formatSavedTo('C:\\Users\\maria\\Documents\\Meeting Notes\\2026-11-24 1000 Weekly product sync')).toBe('Documents\\Meeting Notes')
    expect(formatSavedTo('D:\\Recordings\\Work\\2026-11-24 1000 Sync')).toBe('Recordings\\Work')
  })
})
