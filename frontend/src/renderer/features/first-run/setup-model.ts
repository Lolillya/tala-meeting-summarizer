import { Cpu, KeyRound, Mic, MonitorSpeaker, type LucideIcon } from 'lucide-react'
import type { Devices, SettingsOptions, Status } from '@api'
import { formatMb } from '../settings/settings-model'

/** Where the Whisper model is: not needed, on its way, or failed. */
export type Download = { state: 'idle' } | { state: 'running'; percent: number | null } | { state: 'ready' } | { state: 'failed'; message: string }

export type CheckTone = 'ok' | 'warning' | 'working' | 'failed'

export interface Check {
  key: 'microphone' | 'computer_audio' | 'transcription' | 'summary'
  title: string
  detail: string
  tone: CheckTone
  icon: LucideIcon
  /** 0 to 100 while the model downloads; `null` is an unknown length. */
  bar?: number | null
  note?: string
  retry?: boolean
}

const say = (tone: CheckTone, detail: string): { tone: CheckTone; detail: string } => ({ tone, detail })

export const DOWNLOAD_NOTE = 'You can finish setup now. The model downloads once, then Whisper runs on this PC.'

/** The four checks of "Check your setup", in the words of tala-ui-copy. A problem is a warning, never a block: Finish setup stays on. */
export function buildChecks(devices: Devices, status: Status, options: SettingsOptions, download: Download): Check[] {
  const mic = devices.microphone
  const speakers = devices.computer_audio
  const model = status.whisper_model
  const size = options.whisper_models.find((m) => m.name === model)?.size_mb

  const transcription: Check = { key: 'transcription', title: 'Transcription', icon: Cpu, tone: 'ok', detail: `Whisper ${model} is installed and ready` }
  if (download.state === 'running') {
    const label = `Downloading Whisper ${model}`
    const progress = download.percent === null ? '' : size ? ` · ${download.percent}% of ${formatMb(size)}` : ` · ${download.percent}%`
    Object.assign(transcription, { tone: 'working', detail: label + progress, bar: download.percent, note: DOWNLOAD_NOTE })
  } else if (download.state === 'failed') {
    Object.assign(transcription, { tone: 'failed', detail: download.message, retry: true, note: 'You can finish setup now. Tala tries again the first time it transcribes.' })
  } else if (!status.whisper_model_ready && download.state === 'idle') {
    Object.assign(transcription, { tone: 'warning', detail: `Whisper ${model} isn't downloaded yet` })
  }

  return [
    {
      key: 'microphone',
      title: 'Microphone',
      icon: Mic,
      ...(mic.state === 'ok'
        ? say('ok', mic.name ?? 'Default microphone')
        : mic.state === 'blocked'
          ? say('warning', 'Windows is blocking your microphone. Turn on microphone access for desktop apps.')
          : say('warning', 'Not found. Tala records computer audio only until a mic is found.'))
    },
    {
      key: 'computer_audio',
      title: 'Computer audio',
      icon: MonitorSpeaker,
      ...(speakers.state === 'ok'
        ? say('ok', speakers.name ?? 'Default speakers')
        : say('warning', "Not found. Turn on your speakers or headset. Without it, Others won't appear in the transcript."))
    },
    transcription,
    {
      key: 'summary',
      title: 'Summary',
      icon: KeyRound,
      ...(status.api_key_set
        ? say('ok', 'API key found in ANTHROPIC_API_KEY')
        : say('warning', 'No API key yet. Set ANTHROPIC_API_KEY in your Windows environment variables, then restart Tala. Summaries stay paused until then.'))
    }
  ]
}

/** What a screen reader hears when the download changes state. It leaves out the percentage, so it doesn't speak at every step. */
export function downloadAnnouncement(status: Status, download: Download): string {
  const model = status.whisper_model
  if (download.state === 'running') return `Transcription: downloading Whisper ${model}`
  if (download.state === 'failed') return `Transcription: Whisper ${model} didn't download. ${download.message}`
  if (download.state === 'ready' || status.whisper_model_ready) return `Transcription: Whisper ${model} is installed and ready`
  return ''
}
