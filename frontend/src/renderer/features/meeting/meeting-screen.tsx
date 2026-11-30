import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, Check, Copy, RotateCw, TriangleAlert, X } from 'lucide-react'
import type { MeetingApi, MeetingDetail, MeetingOverlay, MeetingTab } from '@api'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { formatDuration, formatMeetingHeading, formatPeople } from '@/lib/format'
import { DeleteMeetingDialog } from '@/features/meetings/delete-meeting-dialog'
import { StatusPill } from '@/features/meetings/status-pill'
import { InlineAlert } from '@/features/record/inline-alert'
import { AudioTab } from './audio-tab'
import { EditDetailsDialog } from './edit-details-dialog'
import { ExportMenu, MoreMenu } from './meeting-menus'
import { hasTranscript } from './meeting-model'
import { MeetingSidebar } from './meeting-sidebar'
import { SummaryTab } from './summary-tab'
import { TranscriptTab } from './transcript-tab'
import { useMeeting } from './use-meeting'
import { usePlayback } from './use-playback'

interface MeetingScreenProps {
  api: MeetingApi
  meetingId: string
  /** The tab and menu or dialog the dev scenarios open with. */
  initialTab?: MeetingTab
  initialOverlay?: MeetingOverlay
  onBack: () => void
  /** The meeting was deleted. */
  onDeleted: () => void
  /** Tala is working on this meeting (Writing summary after a press, say): open Processing. */
  onOpenProcessing: (meetingId: string) => void
  /** Opens Tala's own Settings. There is no Settings screen yet, so the app passes nothing and the link is plain text. */
  onOpenSettings?: () => void
}

type LoadedProps = MeetingScreenProps & { m: ReturnType<typeof useMeeting>; meeting: MeetingDetail }

function Loaded({ api, meetingId, m, meeting, initialTab = 'summary', initialOverlay, onDeleted, onOpenProcessing, onOpenSettings }: LoadedProps) {
  const [tab, setTab] = useState<MeetingTab>(initialTab)
  const [exportOpen, setExportOpen] = useState(initialOverlay === 'export')
  const [moreOpen, setMoreOpen] = useState(initialOverlay === 'more')
  const [editOpen, setEditOpen] = useState(initialOverlay === 'edit')
  const [deleteOpen, setDeleteOpen] = useState(initialOverlay === 'delete')
  const moreRef = useRef<HTMLButtonElement>(null)
  const playback = usePlayback(api, meetingId, meeting.duration_s)

  const readable = hasTranscript(meeting.status)
  const summaryTab = tab === 'summary'
  // Copy follows what the tab shows: the summary, or the transcript. The Audio tab has nothing to copy.
  const copyWhat = tab === 'transcript' ? (readable ? 'transcript' : null) : summaryTab ? (meeting.has_summary ? 'summary' : meeting.status === 'transcript_ready' ? 'transcript' : null) : null
  const people = formatPeople(meeting.attendee_count)

  const generate = async (): Promise<void> => {
    if (await m.requestSummary()) onOpenProcessing(meetingId)
  }

  return (
    <div className="h-full overflow-y-auto px-10 py-10">
      <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="min-w-0 break-words text-h1">{meeting.title}</h1>
            {/* Read out when the status changes. */}
            <div role="status" aria-label="Meeting status">
              <StatusPill status={meeting.status} />
            </div>
          </div>
          <p className="mt-1 text-body break-words text-fg-secondary tabular-nums">
            {formatMeetingHeading(meeting.started_at, meeting.ended_at)}
            {meeting.duration_s > 0 ? ` · ${formatDuration(meeting.duration_s)}` : ''}
            {meeting.attendee_count > 0 ? ` · ${people}` : ''}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {copyWhat ? (
            <Button variant="outline" onClick={() => void m.copy(copyWhat)}>
              <Copy aria-hidden="true" />
              {copyWhat === 'summary' ? 'Copy summary' : 'Copy transcript'}
            </Button>
          ) : null}
          <ExportMenu
            hasSummary={meeting.has_summary}
            hasTranscript={readable}
            folderPath={meeting.folder_path}
            open={exportOpen}
            onOpenChange={setExportOpen}
            onExport={(format) => void m.exportAs(format)}
            onSaveToFolder={() => void m.saveToFolder()}
          />
          <MoreMenu
            triggerRef={moreRef}
            open={moreOpen}
            onOpenChange={setMoreOpen}
            onOpenFolder={() => void m.openFolder()}
            onEdit={() => setEditOpen(true)}
            onDelete={() => setDeleteOpen(true)}
          />
        </div>
      </header>

      <Tabs value={tab} onValueChange={(v) => setTab(v as MeetingTab)} className="mt-6">
        <TabsList aria-label="Meeting">
          <TabsTrigger value="summary">Summary</TabsTrigger>
          <TabsTrigger value="transcript">Transcript</TabsTrigger>
          <TabsTrigger value="audio">Audio</TabsTrigger>
        </TabsList>

        {/* What an action did: copied, saved, or why it didn't work. Always in the page, so it is read out when it fills. */}
        <div role="status" aria-label="Messages" className="mt-4 empty:hidden">
          {m.notice?.tone === 'ok' ? (
            <p className="flex items-center gap-2 rounded-md bg-secondary px-4 py-2 text-body-sm">
              <Check className="size-4 shrink-0 text-ok-text" aria-hidden="true" />
              <span className="min-w-0 flex-1 break-words">{m.notice.text}</span>
              <Button variant="ghost" size="icon" aria-label="Close message" onClick={m.dismissNotice}>
                <X aria-hidden="true" />
              </Button>
            </p>
          ) : null}
        </div>
        {m.notice?.tone === 'error' ? (
          <div className="mt-4">
            <InlineAlert
              icon={TriangleAlert}
              title="That didn't work"
              action={
                <Button variant="outline" onClick={m.dismissNotice}>
                  Close
                </Button>
              }
            >
              {m.notice.text}
            </InlineAlert>
          </div>
        ) : null}

        <TabsContent value="summary" className="mt-6">
          <div className="flex flex-wrap items-start gap-x-6 gap-y-8">
            <div className="min-w-80 flex-1">
              <SummaryTab
                meeting={meeting}
                modelLabel={m.settings?.claude_model_label ?? null}
                busy={m.busy}
                requestError={m.summaryError}
                onDismissRequestError={m.dismissSummaryError}
                onGenerate={() => void generate()}
                onReadTranscript={() => setTab('transcript')}
                onOpenSettings={onOpenSettings}
              />
            </div>
            <div className="w-55 shrink-0 roomy:w-66">
              <MeetingSidebar meeting={meeting} segments={m.segments} yourName={m.settings?.your_name ?? null} onOpenFolder={() => void m.openFolder()} />
            </div>
          </div>
        </TabsContent>
        <TabsContent value="transcript" className="mt-6">
          <TranscriptTab meeting={meeting} segments={m.segments} load={m.transcriptLoad} position={playback.state.position_s} onSeek={playback.seek} onRetry={m.retryTranscript} />
        </TabsContent>
        <TabsContent value="audio" className="mt-6">
          <AudioTab
            meeting={meeting}
            segments={m.segments}
            state={playback.state}
            onToggle={playback.toggle}
            onSeek={playback.seek}
            onRate={playback.setRate}
            onJumpToTranscript={() => setTab('transcript')}
            onOpenFolder={() => void m.openFolder()}
          />
        </TabsContent>
      </Tabs>

      <EditDetailsDialog meeting={meeting} open={editOpen} onOpenChange={setEditOpen} onSave={m.saveDetails} returnFocusTo={moreRef} />
      <DeleteMeetingDialog
        title={meeting.title}
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        returnFocusTo={moreRef}
        onConfirm={async () => {
          // Windows can't remove a file that is open, even a paused one.
          playback.release()
          const message = await m.remove()
          if (message === null) onDeleted()
          return message
        }}
      />
    </div>
  )
}

/** The Meeting screen: summary, transcript and audio for one finished meeting. */
export function MeetingScreen(props: MeetingScreenProps) {
  const { api, meetingId, onBack, onOpenProcessing } = props
  const m = useMeeting(api, meetingId)
  const movedOn = useRef(false)
  // Whether it is a press or an event that moves on, Processing opens once.
  const openProcessing = useCallback((id: string) => {
    if (movedOn.current) return
    movedOn.current = true
    onOpenProcessing(id)
  }, [onOpenProcessing])
  const status = m.meeting?.status
  // Tala is working on this meeting (or it needs another look): that is the Processing screen, once.
  const working = status === 'writing_summary' || status === 'transcribing' || status === 'transcription_failed'
  useEffect(() => {
    if (working) openProcessing(meetingId)
  }, [working, meetingId, openProcessing])

  if (m.load === 'missing') {
    return (
      <div className="h-full overflow-y-auto px-10 py-10">
        <InlineAlert
          icon={TriangleAlert}
          title="Tala can't find this meeting"
          action={
            <Button variant="outline" onClick={onBack}>
              <ArrowLeft aria-hidden="true" />
              Back to meetings
            </Button>
          }
        >
          It may have been deleted. Your other meetings are still on this PC.
        </InlineAlert>
      </div>
    )
  }
  if (m.load === 'offline') {
    return (
      <div className="h-full overflow-y-auto px-10 py-10">
        <InlineAlert
          icon={TriangleAlert}
          title="Tala isn't responding"
          action={
            <Button variant="outline" onClick={m.reload}>
              <RotateCw aria-hidden="true" />
              Try again
            </Button>
          }
        >
          Close Tala and open it again. Your meetings are saved on this PC.
        </InlineAlert>
      </div>
    )
  }
  if (!m.meeting || working) return <div className="h-full" aria-busy="true" />
  return <Loaded {...props} onOpenProcessing={openProcessing} m={m} meeting={m.meeting} />
}
