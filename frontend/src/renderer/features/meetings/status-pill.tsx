import { Circle, CircleCheck, CircleX, FileText, Loader, type LucideIcon } from 'lucide-react'
import type { MeetingStatus } from '@api'
import { Badge } from '@/components/ui/badge'

type Variant = 'recording' | 'neutral' | 'working' | 'done' | 'failed'

// Status always combines colour, an icon and a word. Wording follows tala-ui-copy.
const PILLS: Record<MeetingStatus, { label: string; variant: Variant; icon: LucideIcon; spin?: boolean }> = {
  recording: { label: 'Recording', variant: 'recording', icon: Circle },
  stopping: { label: 'Saving audio', variant: 'neutral', icon: Loader, spin: true },
  transcribing: { label: 'Transcribing', variant: 'working', icon: Loader, spin: true },
  transcription_failed: { label: 'Transcription failed', variant: 'failed', icon: CircleX },
  transcript_ready: { label: 'Transcript ready', variant: 'neutral', icon: FileText },
  writing_summary: { label: 'Writing summary', variant: 'working', icon: Loader, spin: true },
  summary_failed: { label: 'Summary failed', variant: 'failed', icon: CircleX },
  done: { label: 'Done', variant: 'done', icon: CircleCheck }
}

export function statusLabel(status: MeetingStatus): string {
  return PILLS[status].label
}

/** `progress` adds the running percentage to the word, as in "Transcribing 60%". */
export function StatusPill({ status, progress }: { status: MeetingStatus; progress?: number | null }) {
  const { label, variant, icon: Icon, spin } = PILLS[status]
  return (
    <Badge variant={variant}>
      <Icon className={spin ? 'animate-spin' : undefined} aria-hidden="true" />
      {progress === null || progress === undefined ? label : `${label} ${progress}%`}
    </Badge>
  )
}
