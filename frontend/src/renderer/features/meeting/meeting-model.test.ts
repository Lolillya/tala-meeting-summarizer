import type { MeetingError, TrackInfo } from '@api'
import { attendeeNames, isYou, parseSummary, summaryFailure, talkSeconds, totalWords, transcriptText } from './meeting-model'

const track = (t: 'me' | 'others', words: number | null, talk: number | null): TrackInfo => ({
  track: t,
  file: `${t}.wav`,
  device_name: null,
  size_bytes: 1,
  state: 'done',
  percent: 100,
  words,
  talk_s: talk
})

describe('attendees', () => {
  it('splits on commas and new lines, as the backend counts them', () => {
    expect(attendeeNames('Maria Santos, Ken Ito\nJonas Berg (Kestrel Audio),, ')).toEqual(['Maria Santos', 'Ken Ito', 'Jonas Berg (Kestrel Audio)'])
    expect(attendeeNames('')).toEqual([])
  })

  it('marks the user only on an exact name match from Settings, never by guessing', () => {
    expect(isYou('Maria Santos', 'maria santos ')).toBe(true)
    expect(isYou('Maria', 'Maria Santos')).toBe(false)
    expect(isYou('Maria Santos', null)).toBe(false)
    expect(isYou('Maria Santos', '')).toBe(false)
  })
})

describe('numbers from the tracks', () => {
  it('adds the words only when every track has a count', () => {
    expect(totalWords([track('me', 1812, 1), track('others', 2406, 1)])).toBe(4218)
    expect(totalWords([track('me', 1812, 1), track('others', null, 1)])).toBeNull()
    expect(totalWords([])).toBeNull()
  })

  it('has talk time only when both tracks have it', () => {
    expect(talkSeconds([track('me', 1, 1113), track('others', 1, 1417)])).toEqual({ me: 1113, others: 1417 })
    expect(talkSeconds([track('me', 1, 1113)])).toBeNull()
    expect(talkSeconds([track('me', 1, null), track('others', 1, null)])).toBeNull()
  })
})

describe('transcriptText', () => {
  it('writes one line per segment with the position and Me or Others', () => {
    expect(
      transcriptText([
        { start_s: 842, end_s: 845, speaker: 'me', text: 'Hello.' },
        { start_s: 3671, end_s: 3680, speaker: 'others', text: 'Hi.' }
      ])
    ).toBe('[14:02] Me: Hello.\n[1:01:11] Others: Hi.')
  })
})

describe('summaryFailure', () => {
  const timeout: MeetingError = { code: 'CLAUDE_TIMEOUT', message: 'x', at: new Date(2026, 10, 26, 16, 41).toISOString(), details: { timeout_s: 180 } }
  const now = new Date(2026, 10, 30, 12, 0)

  it('says what happened with the time, then that nothing is lost', () => {
    expect(summaryFailure(timeout, false, now)).toEqual({
      title: "Tala couldn't write the summary",
      body: "Claude didn't answer within 3 minutes (Thu 16:41). Your audio and transcript are saved, so nothing from the meeting is lost."
    })
  })

  it('says the earlier summary is unchanged when there is one', () => {
    expect(summaryFailure(timeout, true, now)).toEqual({
      title: "Tala couldn't write a new summary",
      body: "Claude didn't answer within 3 minutes (Thu 16:41). The summary below is the earlier one, and it hasn't changed."
    })
  })

  it('uses what the backend said for a code it does not know', () => {
    const odd: MeetingError = { code: 'CLAUDE_API_ERROR', message: 'Claude is busy right now.', at: timeout.at, details: {} }
    expect(summaryFailure(odd, false, now).body).toBe('Claude is busy right now. Your audio and transcript are saved, so nothing from the meeting is lost.')
  })
})

describe('parseSummary', () => {
  it('reads headings, paragraphs, lists and a table, and nothing else', () => {
    const blocks = parseSummary('## Overview\nOne line\nsecond line.\n\n## Key decisions\n- A\n- B\n\n## Action items\n| Action | Owner | Due |\n| --- | --- | --- |\n| Fix it | Unassigned | Not stated |\n')
    expect(blocks).toEqual([
      { type: 'heading', text: 'Overview' },
      { type: 'paragraph', text: 'One line second line.' },
      { type: 'heading', text: 'Key decisions' },
      { type: 'list', items: ['A', 'B'] },
      { type: 'heading', text: 'Action items' },
      { type: 'table', header: ['Action', 'Owner', 'Due'], rows: [['Fix it', 'Unassigned', 'Not stated']] }
    ])
  })

  it('splits table cells on unescaped pipes only, and shows an escaped pipe as a pipe', () => {
    const blocks = parseSummary(String.raw`| Action | Owner | Due |
| --- | --- | --- |
| Pick A \| B | Ken Ito | Fri 27 Nov |
`)
    expect(blocks).toEqual([{ type: 'table', header: ['Action', 'Owner', 'Due'], rows: [['Pick A | B', 'Ken Ito', 'Fri 27 Nov']] }])
  })
})
