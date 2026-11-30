import type { Job, JobErrorCode, MeetingStatus, ProcessingMeeting, Track, TrackInfo } from '@api'
import { formatClock, formatDuration, formatSavedTo, formatWords } from '@/lib/format'

/** How a step looks: the icon and colour come from this, always together with the words. */
export type StepTone = 'done' | 'working' | 'failed' | 'warn' | 'silent' | 'waiting' | 'idle'

export interface Step {
  key: string
  tone: StepTone
  label: string
  /** The right-hand text: a count, a percentage or a short state. */
  detail: string | null
  /** A progress bar under the label. `percent: null` is the indeterminate one. */
  bar?: { percent: number | null; tone: 'working' | 'failed' }
  /** One line of plain explanation under the label. */
  note?: string
}

export type FooterAction = 'back' | 'try-again' | 'use-base' | 'transcribe-now' | 'open-settings' | 'delete' | 'new-recording'

export interface Footer {
  text: string
  /** In the order they appear; the last one is the primary button (back is always the only one). */
  actions: FooterAction[]
}

export interface ProcessingModel {
  steps: Step[]
  footer: Footer
  /** What the header badge shows. `percent` is the running track's, like the line in the list. */
  badge: { status: MeetingStatus; percent: number | null }
  /** The Recording panel's Length, Your mic, Computer audio and Saved to. */
  facts: { length: string; mic: string; computerAudio: string; savedTo: string }
}

const NAMES: Record<Track, { title: string; lower: string }> = {
  me: { title: 'Your mic', lower: 'your mic' },
  others: { title: 'Computer audio', lower: 'computer audio' }
}

const WHISPER_NOTE = 'Whisper runs on this PC. Nothing is uploaded at this step.'
const CLAUDE_NOTE = 'Only the transcript text goes to Claude. Your audio stays on this PC.'
const SAFE = 'The audio is saved, so nothing from the meeting is lost.'

function numberDetail(details: Record<string, unknown>, key: string): number | null {
  const value = details[key]
  return typeof value === 'number' ? value : null
}

function trackDetail(details: Record<string, unknown>): Track | null {
  return details['track'] === 'me' || details['track'] === 'others' ? details['track'] : null
}

/** The tracks as the screen shows them: a running job's numbers win over the meeting's. */
function liveTracks(meeting: ProcessingMeeting, job: Job | null): TrackInfo[] {
  const running = job && (job.state === 'queued' || job.state === 'running') && job.kind === 'transcribe'
  return meeting.tracks.map((t) => {
    const live = running ? job.tracks?.find((j) => j.track === t.track) : undefined
    return live ? { ...t, state: live.state, percent: live.percent, words: live.words } : t
  })
}

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

function audioSaved(meeting: ProcessingMeeting): Step {
  return {
    key: 'audio',
    tone: 'done',
    label: 'Audio saved',
    detail: `${count(meeting.tracks.length, 'track', 'tracks')} · ${formatDuration(meeting.duration_s)}`
  }
}

const summaryStep = (): Step => ({ key: 'summary', tone: 'waiting', label: 'Meeting summary', detail: 'You start it' })

function doneStep(t: TrackInfo): Step {
  return { key: t.track, tone: 'done', label: `${NAMES[t.track].title} transcribed`, detail: formatWords(t.words ?? 0) }
}

function transcribingSteps(meeting: ProcessingMeeting, job: Job | null): Step[] {
  const steps: Step[] = [audioSaved(meeting)]
  const model = job?.whisper_model ?? 'small'
  if (job && (job.state === 'queued' || job.stage === null)) {
    steps.push({ key: 'prep', tone: 'waiting', label: 'Waiting for its turn', detail: null })
  } else if (job?.stage === 'downloading_model') {
    steps.push({ key: 'prep', tone: 'working', label: `Downloading Whisper ${model}`, detail: job.percent === null ? null : `${job.percent}%`, bar: { percent: job.percent, tone: 'working' } })
  } else if (job?.stage === 'loading_model') {
    steps.push({ key: 'prep', tone: 'working', label: `Loading Whisper ${model}`, detail: null })
  }
  for (const t of liveTracks(meeting, job)) {
    if (t.state === 'done') steps.push(doneStep(t))
    else if (t.state === 'silent') steps.push({ key: t.track, tone: 'silent', label: `No sound on ${NAMES[t.track].lower}`, detail: 'Silent' })
    else if (t.state === 'running') {
      steps.push({
        key: t.track,
        tone: 'working',
        label: `Transcribing ${NAMES[t.track].lower}`,
        detail: `${t.percent}%`,
        bar: { percent: t.percent, tone: 'working' },
        note: WHISPER_NOTE
      })
    } else steps.push({ key: t.track, tone: 'waiting', label: NAMES[t.track].title, detail: 'Waiting' })
  }
  if (job?.stage === 'merging') steps.push({ key: 'merge', tone: 'working', label: 'Putting the transcript together', detail: null })
  steps.push(summaryStep())
  return steps
}

function writingSteps(meeting: ProcessingMeeting): Step[] {
  return [
    audioSaved(meeting),
    ...meeting.tracks.filter((t) => t.state === 'done').map(doneStep),
    { key: 'summary', tone: 'working', label: 'Writing summary', detail: null, bar: { percent: null, tone: 'working' }, note: CLAUDE_NOTE }
  ]
}

interface Failure {
  /** The track a failure names, with where it stopped. */
  track: Track | null
  percent: number | null
}

/** A failed transcription: the steps, the explanation under the step it belongs to, and what the user can do. */
function failedModel(meeting: ProcessingMeeting): Pick<ProcessingModel, 'steps' | 'footer'> {
  const err = meeting.error
  // A code the contract adds later still compiles and lands on the default branch.
  const code: JobErrorCode | (string & Record<never, never>) = err?.code ?? 'TRANSCRIPTION_ERROR'
  const details = err?.details ?? {}
  const failure: Failure = { track: trackDetail(details), percent: numberDetail(details, 'percent') }
  const interrupted = code === 'TRANSCRIPTION_INTERRUPTED'

  const rowFor = (t: TrackInfo): Step => {
    const names = NAMES[t.track]
    const named = failure.track === t.track
    if (code === 'SILENT_RECORDING' || t.state === 'silent') return { key: t.track, tone: 'silent', label: `No sound on ${names.lower}`, detail: 'Silent' }
    if (code === 'NO_SPEECH') {
      return (t.words ?? 0) === 0 ? { key: t.track, tone: 'failed', label: `No speech on ${names.lower}`, detail: '0 words' } : doneStep(t)
    }
    if (code === 'RECORDING_INTERRUPTED') return { key: t.track, tone: 'idle', label: names.title, detail: 'Not transcribed yet' }
    if (named || t.state === 'failed') {
      const percent = named && failure.percent !== null ? failure.percent : t.percent
      return {
        key: t.track,
        tone: 'failed',
        label: `${interrupted ? "Couldn't finish" : "Couldn't transcribe"} ${names.lower}`,
        detail: `Stopped at ${percent}%`,
        bar: { percent, tone: 'failed' }
      }
    }
    if (t.state === 'done') return doneStep(t)
    return { key: t.track, tone: 'idle', label: names.title, detail: 'Not transcribed yet' }
  }

  const lostAudio = code === 'RECORDING_INTERRUPTED' && (numberDetail(details, 'recorded_s') ?? meeting.duration_s) === 0
  const rows = lostAudio ? [] : meeting.tracks.map(rowFor)
  const first: Step = lostAudio
    ? { key: 'audio', tone: 'warn', label: 'No audio was saved', detail: null }
    : code === 'RECORDING_INTERRUPTED'
      ? { key: 'audio', tone: 'warn', label: 'Recording stopped early', detail: `${count(meeting.tracks.length, 'track', 'tracks')} · ${formatDuration(meeting.duration_s)} saved` }
      : audioSaved(meeting)

  // Which row carries the explanation: the failed track it names, otherwise the last track row.
  const noteAt = rows.findIndex((r) => r.tone === 'failed' && r.bar !== undefined && failure.track !== null && r.key === failure.track)
  const at = noteAt >= 0 ? noteAt : rows.length - 1
  const withNote = (note: string): Step[] => {
    if (rows.length === 0) return [{ ...first, note }]
    return [first, ...rows.map((r, i) => (i === at ? { ...r, note } : r))]
  }

  const minutes = formatDuration(meeting.duration_s)
  const trackList = meeting.tracks.length > 1 ? 'either track' : 'the track'
  const tryAgain: FooterAction[] = ['try-again']
  let steps: Step[]
  let footer: Footer

  switch (code) {
    case 'WHISPER_OUT_OF_MEMORY': {
      steps = withNote(`Whisper ran out of memory on this PC. ${SAFE}`)
      const canSwitch = details['whisper_model'] !== 'base'
      footer = canSwitch
        ? { text: 'Try again, or switch to the smaller base model. It needs about half the memory.', actions: ['use-base', 'try-again'] }
        : { text: 'Try again. If it keeps happening, close other apps to free up memory.', actions: tryAgain }
      break
    }
    case 'TRANSCRIPTION_INTERRUPTED': {
      steps = withNote(`Tala closed while transcribing. ${SAFE}`)
      const finished = meeting.tracks.filter((t) => t.state === 'done' && (t.words ?? 0) > 0 && t.track !== failure.track)
      const remaining = meeting.tracks.filter((t) => !finished.includes(t))
      footer = {
        text:
          finished.length > 0
            ? `Try again to finish. ${NAMES[finished[0].track].title} is already transcribed, so only ${remaining.map((t) => NAMES[t.track].lower).join(' and ')} runs again.`
            : 'Try again to finish. Tala starts the transcription again.',
        actions: tryAgain
      }
      break
    }
    case 'SILENT_RECORDING':
      steps = withNote(`Tala found no sound on ${trackList} for the whole ${minutes}, so there's nothing to transcribe. The audio files are kept.`)
      footer = { text: 'Before your next meeting, use the sound check on the Record screen to see both levels move.', actions: ['delete', 'new-recording'] }
      break
    case 'NO_SPEECH':
      steps = withNote("Tala heard sound but no words. This can happen with music, background noise or a language Whisper didn't recognise.")
      footer = { text: "If the meeting wasn't in the language Whisper detected, choose its language in Settings, then try again.", actions: ['open-settings', 'try-again'] }
      break
    case 'RECORDING_INTERRUPTED':
      if (lostAudio) {
        steps = withNote('Tala or Windows closed before any audio was saved, so there is nothing to transcribe.')
        footer = { text: 'This meeting has no recording. You can delete it.', actions: ['delete'] }
      } else {
        steps = withNote(`Tala or Windows closed during the recording. The audio up to ${meeting.ended_at ? formatClock(meeting.ended_at) : 'that point'} is saved, so nothing before that is lost.`)
        footer = { text: 'Transcribe what was saved. Whisper runs on this PC, and nothing is uploaded.', actions: ['transcribe-now'] }
      }
      break
    case 'DISK_FULL': {
      const row: Step = { key: 'disk', tone: 'failed', label: "Couldn't finish saving", detail: 'Disk full', note: `The disk filled up while Tala was working. ${SAFE}` }
      steps = [first, ...rows, row]
      footer = { text: 'Free up space on this PC, then try again.', actions: tryAgain }
      break
    }
    default: {
      // Any other code (a failed model download, no internet, an unexpected error): say what the backend said.
      const note = `${err?.message ?? 'Whisper stopped before it finished.'} ${SAFE}`.trim()
      steps = withNote(note)
      footer = { text: "Try again. Tala only does what isn't finished yet.", actions: tryAgain }
    }
  }

  // No summary row when there is nothing to write one from.
  return { steps: lostAudio ? steps : [...steps, summaryStep()], footer }
}

/** Everything the Processing screen draws, from the meeting and its running job (if any). */
export function buildProcessing(meeting: ProcessingMeeting, job: Job | null): ProcessingModel {
  const device = (t: Track): string => meeting.tracks.find((x) => x.track === t)?.device_name ?? '—'
  const facts = {
    length: meeting.duration_s > 0 ? formatDuration(meeting.duration_s) : '—',
    mic: device('me'),
    computerAudio: device('others'),
    savedTo: formatSavedTo(meeting.folder_path)
  }

  if (meeting.status === 'transcription_failed') {
    const failed = failedModel(meeting)
    return { ...failed, badge: { status: meeting.status, percent: null }, facts }
  }

  const back: Footer = {
    text: meeting.status === 'writing_summary' ? 'You can keep working. Tala shows a notification when the summary is ready.' : 'You can keep working. Tala lets you know when the transcript is ready.',
    actions: ['back']
  }
  if (meeting.status === 'writing_summary') return { steps: writingSteps(meeting), footer: back, badge: { status: meeting.status, percent: null }, facts }

  const running = liveTracks(meeting, job).find((t) => t.state === 'running')
  return { steps: transcribingSteps(meeting, job), footer: back, badge: { status: meeting.status, percent: running?.percent ?? null }, facts }
}
