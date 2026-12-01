import { useEffect, useState } from 'react'
import type { MeetingDetail } from '@api'
import { createHttp, seg } from '@api/http/client'
import { formatDuration, formatMeetingHeading } from '@/lib/format'
import { useBackend } from '@/lib/use-backend'
import { SummaryBody } from './summary-body'

/**
 * The page Electron prints for Export > PDF (`?print=<meeting id>`, in a hidden window): the summary as it shows on
 * screen, always in the light theme, with no sidebar, tabs or buttons. It sets `data-print` on <html> for main to read.
 */
export function PrintView({ meetingId }: { meetingId: string }) {
  const backend = useBackend()
  const [meeting, setMeeting] = useState<MeetingDetail | null>(null)
  const baseUrl = backend.state === 'ready' ? backend.baseUrl : null
  const token = backend.state === 'ready' ? backend.token : null

  // Never the app's theme, and not saved: this window is only for printing.
  useEffect(() => {
    document.documentElement.dataset.theme = 'light'
  }, [])

  useEffect(() => {
    if (baseUrl === null || token === null) return
    let live = true
    createHttp({ baseUrl, token })
      .json<MeetingDetail>('GET', `/meetings/${seg(meetingId)}`)
      .then(
        (m) => live && setMeeting(m),
        () => void (document.documentElement.dataset.print = 'error')
      )
    return () => {
      live = false
    }
  }, [baseUrl, token, meetingId])

  useEffect(() => {
    if (!meeting) return
    if (!meeting.summary_markdown) {
      document.documentElement.dataset.print = 'error'
      return
    }
    void document.fonts.ready.then(() => void (document.documentElement.dataset.print = 'ready'))
  }, [meeting])

  if (!meeting?.summary_markdown) return null
  return (
    <main className="mx-auto max-w-[44rem] bg-background px-2 py-2 text-foreground">
      <h1 className="break-words text-h1">{meeting.title}</h1>
      <p className="mt-1 text-body break-words text-fg-secondary tabular-nums">
        {formatMeetingHeading(meeting.started_at, meeting.ended_at)}
        {meeting.duration_s > 0 ? ` · ${formatDuration(meeting.duration_s)}` : ''}
      </p>
      <p className="mt-6 text-caption text-fg-secondary">Written by {meeting.summary_model_label ?? 'Claude'}</p>
      <div className="mt-4">
        <SummaryBody markdown={meeting.summary_markdown} />
      </div>
    </main>
  )
}
