import type { Job, MeetingError, ProcessingMeeting, TrackInfo } from '@api'
import { buildProcessing } from './processing-model'

const track = (t: 'me' | 'others', state: TrackInfo['state'], percent: number, words: number | null): TrackInfo => ({
  track: t,
  file: t === 'me' ? 'mic.wav' : 'computer.wav',
  device_name: t === 'me' ? 'Microphone Array (Realtek)' : 'Speakers (Realtek)',
  size_bytes: 1,
  state,
  percent,
  words,
  talk_s: null
})

function meeting(over: Partial<ProcessingMeeting> = {}): ProcessingMeeting {
  return {
    id: 'mtg_1',
    title: 'Budget check-in',
    started_at: '2026-11-28T15:30:00Z',
    ended_at: '2026-11-28T15:52:00Z',
    duration_s: 1320,
    attendees: 'Maria Santos, Ken Ito',
    status: 'transcription_failed',
    error: null,
    active_job_id: null,
    folder_path: 'C:\\Users\\maria\\Documents\\Meeting Notes\\2026-11-28 1530 Budget check-in',
    tracks: [track('me', 'done', 100, 1812), track('others', 'done', 100, 2406)],
    ...over
  }
}

const error = (code: string, details: Record<string, unknown> = {}): MeetingError => ({ code, message: `backend says ${code}`, at: '2026-11-28T15:53:00Z', details })

function job(over: Partial<Job> = {}): Job {
  return {
    id: 'job_1',
    kind: 'transcribe',
    meeting_id: 'mtg_1',
    state: 'running',
    stage: 'transcribing',
    percent: 80,
    tracks: [
      { track: 'me', state: 'done', percent: 100, words: 1812 },
      { track: 'others', state: 'running', percent: 60, words: null }
    ],
    whisper_model: 'small',
    message: null,
    error: null,
    created_at: '2026-11-28T15:53:00Z',
    started_at: '2026-11-28T15:53:00Z',
    finished_at: null,
    ...over
  }
}

const labels = (m: ReturnType<typeof buildProcessing>): string[] => m.steps.map((s) => s.label)

describe('Transcribing', () => {
  const running = meeting({ status: 'transcribing', tracks: [track('me', 'pending', 0, null), track('others', 'pending', 0, null)] })

  it('shows the running track and its percentage, like the design, from the job', () => {
    const m = buildProcessing(running, job())
    expect(labels(m)).toEqual(['Audio saved', 'Your mic transcribed', 'Transcribing computer audio', 'Meeting summary'])
    expect(m.steps[1].detail).toBe('1,812 words')
    expect(m.steps[2]).toMatchObject({ detail: '60%', bar: { percent: 60, tone: 'working' } })
    expect(m.steps[3]).toMatchObject({ detail: 'You start it' })
    expect(m.badge).toEqual({ status: 'transcribing', percent: 60 })
    expect(m.footer.actions).toEqual(['back'])
  })

  it('shows waiting and the model steps before a track starts', () => {
    expect(labels(buildProcessing(running, job({ state: 'queued', stage: null, tracks: null, percent: null })))).toContain('Waiting for its turn')
    const downloading = buildProcessing(running, job({ stage: 'downloading_model', percent: 30, tracks: null }))
    expect(downloading.steps[1]).toMatchObject({ label: 'Downloading Whisper small', detail: '30%' })
    expect(downloading.badge.percent).toBeNull()
  })

  it('shows the merge step once both tracks are done', () => {
    const merging = job({
      stage: 'merging',
      percent: 100,
      tracks: [
        { track: 'me', state: 'done', percent: 100, words: 1 },
        { track: 'others', state: 'done', percent: 100, words: 2 }
      ]
    })
    expect(labels(buildProcessing(running, merging))).toContain('Putting the transcript together')
  })

  it('never offers anything but Back to meetings', () => {
    expect(buildProcessing(running, null).footer.actions).toEqual(['back'])
  })
})

describe('Writing summary', () => {
  it('has an indeterminate bar, the privacy note and no percentage', () => {
    const m = buildProcessing(meeting({ status: 'writing_summary' }), job({ kind: 'summary', stage: 'writing_summary', percent: null, tracks: null }))
    expect(labels(m)).toEqual(['Audio saved', 'Your mic transcribed', 'Computer audio transcribed', 'Writing summary'])
    expect(m.steps[3]).toMatchObject({ bar: { percent: null }, note: 'Only the transcript text goes to Claude. Your audio stays on this PC.' })
    expect(m.badge).toEqual({ status: 'writing_summary', percent: null })
    expect(m.footer.text).toContain('notification when the summary is ready')
  })
})

describe('Transcription failed', () => {
  const stopped = [track('me', 'done', 100, 1812), track('others', 'failed', 41, null)]

  it('out of memory: stopped at the percentage, with Use base model and Try again', () => {
    const m = buildProcessing(meeting({ tracks: stopped, error: error('WHISPER_OUT_OF_MEMORY', { track: 'others', percent: 41, whisper_model: 'small' }) }), null)
    expect(m.steps[2]).toMatchObject({ label: "Couldn't transcribe computer audio", detail: 'Stopped at 41%', bar: { percent: 41, tone: 'failed' } })
    expect(m.steps[2].note).toContain('Whisper ran out of memory on this PC.')
    expect(m.footer.actions).toEqual(['use-base', 'try-again'])
    expect(m.badge.status).toBe('transcription_failed')
  })

  it('out of memory on the base model: no Use base model', () => {
    const m = buildProcessing(meeting({ tracks: stopped, error: error('WHISPER_OUT_OF_MEMORY', { track: 'others', percent: 41, whisper_model: 'base' }) }), null)
    expect(m.footer.actions).toEqual(['try-again'])
  })

  it('silent recording: both tracks silent, Delete meeting and New recording, no Try again', () => {
    const m = buildProcessing(meeting({ tracks: [track('me', 'silent', 0, null), track('others', 'silent', 0, null)], error: error('SILENT_RECORDING') }), null)
    expect(labels(m).slice(1, 3)).toEqual(['No sound on your mic', 'No sound on computer audio'])
    expect(m.steps[2].note).toContain('no sound on either track for the whole 22 min')
    expect(m.footer.actions).toEqual(['delete', 'new-recording'])
  })

  it('no speech: 0 words on each track, Open settings and Try again', () => {
    const m = buildProcessing(meeting({ tracks: [track('me', 'done', 100, 0), track('others', 'done', 100, 0)], error: error('NO_SPEECH') }), null)
    expect(m.steps.slice(1, 3).map((s) => [s.label, s.detail])).toEqual([
      ['No speech on your mic', '0 words'],
      ['No speech on computer audio', '0 words']
    ])
    expect(m.footer.actions).toEqual(['open-settings', 'try-again'])
  })

  it('recording interrupted: saved up to the end time, Transcribe now only', () => {
    const m = buildProcessing(
      meeting({ duration_s: 840, tracks: [track('me', 'pending', 0, null), track('others', 'pending', 0, null)], error: error('RECORDING_INTERRUPTED', { recorded_s: 840 }) }),
      null
    )
    expect(m.steps[0]).toMatchObject({ label: 'Recording stopped early', tone: 'warn', detail: '2 tracks · 14 min saved' })
    expect(m.steps[1]).toMatchObject({ label: 'Your mic', detail: 'Not transcribed yet' })
    expect(m.footer.actions).toEqual(['transcribe-now'])
  })

  it('recording interrupted with nothing saved: Delete meeting, no summary row', () => {
    const m = buildProcessing(meeting({ duration_s: 0, tracks: [], error: error('RECORDING_INTERRUPTED', { recorded_s: 0 }) }), null)
    expect(m.steps[0].label).toBe('No audio was saved')
    expect(labels(m)).not.toContain('Meeting summary')
    expect(m.footer.actions).toEqual(['delete'])
    expect(m.facts.length).toBe('—')
  })

  it('transcription interrupted: only the unfinished track runs again, and only Try again is offered', () => {
    const m = buildProcessing(meeting({ tracks: stopped, error: error('TRANSCRIPTION_INTERRUPTED', { track: 'others', percent: 41 }) }), null)
    expect(m.steps[2].label).toBe("Couldn't finish computer audio")
    expect(m.footer).toEqual({ text: 'Try again to finish. Your mic is already transcribed, so only computer audio runs again.', actions: ['try-again'] })
  })

  it('an unknown code says what the backend said and offers Try again', () => {
    const m = buildProcessing(meeting({ tracks: stopped, error: error('MODEL_DOWNLOAD_FAILED', { whisper_model: 'small' }) }), null)
    expect(m.steps.map((s) => s.note).join(' ')).toContain('backend says MODEL_DOWNLOAD_FAILED')
    expect(m.footer.actions).toEqual(['try-again'])
  })

  it('never says "minutes", in any failure', () => {
    for (const code of ['WHISPER_OUT_OF_MEMORY', 'TRANSCRIPTION_ERROR', 'SILENT_RECORDING', 'NO_SPEECH', 'RECORDING_INTERRUPTED', 'TRANSCRIPTION_INTERRUPTED', 'DISK_FULL', 'NO_INTERNET']) {
      const m = buildProcessing(meeting({ tracks: stopped, error: error(code, { track: 'others', percent: 41, recorded_s: 60 }) }), null)
      expect(JSON.stringify(m).toLowerCase()).not.toContain('minutes')
    }
  })
})

describe('Recording facts', () => {
  it('shortens where the files are saved', () => {
    expect(buildProcessing(meeting(), null).facts).toEqual({ length: '22 min', mic: 'Microphone Array (Realtek)', computerAudio: 'Speakers (Realtek)', savedTo: 'Documents\\Meeting Notes' })
  })
})
