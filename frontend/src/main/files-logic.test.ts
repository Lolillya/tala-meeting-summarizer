import { describe, expect, it } from 'vitest'
import { dispositionName, InputError, isDriveLetterPath, notificationText, parseExportArg, parseMeetingArg, parseNotifyArg, pdfFileName, safeFileName } from './files-logic'

const ID = 'mtg_4f1c2a9b0d3e4c7f8a1b2c3d4e5f6a7b'

describe('dispositionName', () => {
  it('reads the quoted filename', () => {
    expect(dispositionName('attachment; filename="2026-11-24 1000 Weekly product sync.md"')).toBe('2026-11-24 1000 Weekly product sync.md')
  })
  it('prefers filename* (RFC 5987) and decodes it', () => {
    expect(dispositionName(`attachment; filename="x.md"; filename*=UTF-8''Caf%C3%A9%20sync.md`)).toBe('Café sync.md')
  })
  it('is null without a header or a name', () => {
    expect(dispositionName(null)).toBeNull()
    expect(dispositionName('attachment')).toBeNull()
  })
})

describe('safeFileName', () => {
  it('keeps a basename only', () => {
    expect(safeFileName('..\\..\\evil.exe', 'md', 'Meeting')).toBe('evil.exe.md')
    expect(safeFileName('C:\\x\\y.md', 'md', 'Meeting')).toBe('y.md')
    expect(safeFileName('../../a/b.docx', 'docx', 'Meeting')).toBe('b.docx')
  })
  it('removes what Windows refuses and trailing dots', () => {
    expect(safeFileName('Budget: a/b? *.txt', 'txt', 'Meeting')).toBe('b.txt') // "a/" is a folder part
    expect(safeFileName('Q3 <plan>|v2. ', 'md', 'Meeting')).toBe('Q3 planv2.md')
  })
  it('avoids reserved device names and empty names', () => {
    expect(safeFileName('CON.md', 'md', 'Meeting')).toBe('_CON.md')
    expect(safeFileName('', 'md', 'Meeting')).toBe('Meeting.md')
    expect(safeFileName('...', 'md', 'Meeting')).toBe('Meeting.md')
  })
  it('limits the length', () => {
    expect(safeFileName('a'.repeat(400), 'md', 'Meeting').length).toBe(123)
  })
})

describe('safeFileName reserved names', () => {
  it.each(['NUL.txt', 'con', 'CONIN$', 'conout$', 'COM¹', 'lpt³.x'])('prefixes %s', (n) => expect(safeFileName(`${n}`, 'md', 'Meeting')).toBe(`_${n}.md`))
  it('leaves a normal name alone', () => expect(safeFileName('Console notes', 'md', 'Meeting')).toBe('Console notes.md'))
})

describe('pdfFileName', () => {
  it('uses the local date, time and title', () => {
    const d = new Date(2026, 10, 24, 10, 0)
    expect(pdfFileName('Weekly product sync', d.toISOString())).toBe('2026-11-24 1000 Weekly product sync.pdf')
  })
  it('keeps the date when the title has slashes, like the backend', () => {
    const d = new Date(2026, 10, 24, 10, 0)
    expect(pdfFileName('1:1 w/ Sam', d.toISOString())).toBe('2026-11-24 1000 11 w- Sam.pdf')
    expect(pdfFileName('Files: a/b? *', d.toISOString())).toBe('2026-11-24 1000 Files a-b.pdf')
    expect(pdfFileName('a\\b|c', d.toISOString())).toBe('2026-11-24 1000 a-b-c.pdf')
  })
  it('strips direction marks', () => {
    expect(pdfFileName('Sy\u202Enc\u200F', 'nope')).toBe('Sync.pdf')
  })
  it('copes with a bad date', () => {
    expect(pdfFileName('Sync', 'nope')).toBe('Sync.pdf')
  })
})

describe('isDriveLetterPath', () => {
  it.each(['C:\\Users\\me', 'd:/meetings', 'E:\\'])('accepts %s', (p) => expect(isDriveLetterPath(p)).toBe(true))
  it.each(['\\\\host\\share\\x', '//host/share/x', '\\\\?\\C:\\x', '\\\\.\\C:\\x', 'C:relative', 'relative\\x', '', 42, null])('refuses %s', (p) => expect(isDriveLetterPath(p)).toBe(false))
})

describe('argument validation', () => {
  it('accepts exact arguments', () => {
    expect(parseMeetingArg({ meetingId: ID })).toBe(ID)
    expect(parseExportArg({ meetingId: ID, format: 'docx' })).toEqual({ meetingId: ID, format: 'docx' })
    expect(parseNotifyArg({ kind: 'summary', meetingId: ID })).toEqual({ kind: 'summary', meetingId: ID })
  })
  it.each([
    ['a path field', { meetingId: ID, path: 'C:\\x' }],
    ['a folder_path field', { meetingId: ID, folder_path: 'C:\\x' }],
    ['no id', {}],
    ['a short id', { meetingId: 'mtg_1' }],
    ['a path as the id', { meetingId: '..\\..\\x' }],
    ['an upper-case id', { meetingId: ID.toUpperCase() }],
    ['a string', ID],
    ['null', null],
    ['an array', [ID]]
  ])('refuses %s', (_name, arg) => expect(() => parseMeetingArg(arg)).toThrow(InputError))
  it('refuses a bad format, kind, or extra field', () => {
    expect(() => parseExportArg({ meetingId: ID, format: 'pdf' })).toThrow(InputError)
    expect(() => parseExportArg({ meetingId: ID, format: '../x' })).toThrow(InputError)
    expect(() => parseExportArg({ meetingId: ID, format: 'md', defaultPath: 'C:\\x.md' })).toThrow(InputError)
    expect(() => parseNotifyArg({ kind: 'model_download', meetingId: ID })).toThrow(InputError)
  })
})

describe('notificationText', () => {
  it('names the meeting and never says minutes', () => {
    const t = notificationText('summary', 'Weekly product sync')
    expect(t).toEqual({ title: 'Summary ready', body: 'Tala finished the summary for “Weekly product sync”.' })
    expect(notificationText('transcript', null).body).toContain('your meeting')
    expect(notificationText('summary', 'x'.repeat(200)).body.length).toBeLessThan(120)
  })
})
