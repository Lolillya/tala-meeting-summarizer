import { useState, type ReactNode } from 'react'
import { CircleCheck, Circle, ExternalLink, HardDrive, Loader, MicOff, Monitor, Mic, RotateCw, Settings, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { TalaApi } from '@api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { formatClock, formatGb, formatTimer } from '@/lib/format'
import { cn } from '@/lib/utils'
import { InlineAlert } from './inline-alert'
import { LevelMeter, type MeterStatus } from './level-meter'
import { RecordButton, type RecordButtonState } from './record-button'
import { useRecorder, type StoppedHandler } from './use-recorder'
import { WhoTalking } from './who-talking'

const GB = 1024 ** 3

type Recorder = ReturnType<typeof useRecorder>

interface RecordScreenProps {
  api: TalaApi
  /** Opens Tala's own Settings. There is no Settings screen yet, so the app passes nothing. */
  onOpenSettings?: () => void
  /** False while another screen is open. The screen stays mounted so a recording keeps its state. */
  active?: boolean
  /** The audio is saved and Tala is moving on to transcribing it. The app opens the Processing screen. */
  onStopped?: StoppedHandler
}

function openWindowsSettings(page: 'ms-settings:privacy-microphone' | 'ms-settings:sound'): void {
  void window.tala?.openSettingsPage(page)
}

function AlertButton({ icon: Icon, onClick, children }: { icon: LucideIcon; onClick: () => void; children: ReactNode }) {
  return (
    <Button variant="outline" onClick={onClick}>
      <Icon aria-hidden="true" />
      {children}
    </Button>
  )
}

/** The alerts for a ready screen: a refused start, a service that isn't answering, or a device problem. */
function readyAlerts(r: Recorder, onOpenSettings: () => void): ReactNode[] {
  const alerts: ReactNode[] = []
  const tryAgain = (
    <AlertButton icon={RotateCw} onClick={() => void r.refreshDevices()}>
      Try again
    </AlertButton>
  )
  const { devices, startError } = r

  if (r.offline) {
    alerts.push(
      <InlineAlert key="offline" icon={TriangleAlert} title="Tala isn't responding" action={tryAgain}>
        Close Tala and open it again. Your earlier meetings are saved on this PC.
      </InlineAlert>
    )
  }
  if (startError?.code === 'DISK_FULL') {
    const free = typeof startError.details['free_bytes'] === 'number' ? formatGb(startError.details['free_bytes']) : null
    const required = typeof startError.details['required_bytes'] === 'number' ? Math.round(startError.details['required_bytes'] / GB) : 2
    alerts.push(
      <InlineAlert
        key="disk"
        icon={HardDrive}
        title="This PC is almost out of space"
        action={
          <AlertButton icon={Settings} onClick={onOpenSettings}>
            Open settings
          </AlertButton>
        }
      >
        Tala needs {required} GB free to start a recording{free ? `, and this drive has ${free} GB left` : ''}. Free up space, or pick a folder on another
        drive in Settings. Then start recording again.
      </InlineAlert>
    )
  } else if (startError && startError.code !== 'MICROPHONE_BLOCKED') {
    alerts.push(
      <InlineAlert key="start" icon={TriangleAlert} title="Tala couldn't start recording">
        {startError.message}
      </InlineAlert>
    )
  }
  if (devices?.microphone.state === 'blocked') {
    alerts.push(
      <InlineAlert
        key="blocked"
        icon={MicOff}
        title="Windows is blocking your microphone"
        action={
          <AlertButton icon={ExternalLink} onClick={() => openWindowsSettings('ms-settings:privacy-microphone')}>
            Open settings
          </AlertButton>
        }
      >
        Turn on microphone access for desktop apps, then try again.
      </InlineAlert>
    )
  }
  if (devices?.microphone.state === 'not_found') {
    alerts.push(
      <InlineAlert key="no-mic" icon={MicOff} title="Tala can't find a microphone" action={tryAgain}>
        Plug in a headset or turn on your mic, then try again. Without it, Me won&apos;t appear in the transcript.
      </InlineAlert>
    )
  }
  if (devices?.computer_audio.state === 'not_found') {
    alerts.push(
      <InlineAlert key="no-computer" icon={TriangleAlert} title="Tala can't hear your computer audio" action={tryAgain}>
        Turn on your speakers or headset, then try again. Without it, Others won&apos;t appear in the transcript.
      </InlineAlert>
    )
  }
  return alerts
}

function recordNote(r: Recorder): string {
  const { devices, startError } = r
  if (!r.form.consent) return 'Tick the consent box to start'
  if (devices?.microphone.state === 'blocked') return 'Turn on microphone access first'
  if (startError?.code === 'DISK_FULL') return 'Needs 2 GB free on this drive'
  if (devices?.computer_audio.state === 'not_found') return 'Records your mic only until computer audio is found'
  if (devices?.microphone.state === 'not_found') return 'Records computer audio only until a mic is found'
  return 'Records your mic and computer audio'
}

function ReadyView({ r, onOpenSettings }: { r: Recorder; onOpenSettings: () => void }) {
  const { form, devices } = r
  const blocked = devices?.microphone.state === 'blocked'
  const canStart = form.consent && !blocked && !r.offline && devices !== null && r.phase === 'idle'
  const buttonState: RecordButtonState = canStart ? 'idle' : 'disabled'
  const alerts = readyAlerts(r, onOpenSettings)
  const micStatus: MeterStatus = devices?.microphone.state ?? 'ok'
  const computerStatus: MeterStatus = devices?.computer_audio.state === 'not_found' ? 'not_found' : 'ok'
  const quiet = devices?.computer_audio.state === 'ok' && !r.heardOthers && !r.startError

  return (
    <div className="h-full overflow-y-auto px-10 py-10">
      <h1 className="text-h1">New recording</h1>
      <p className="mt-1 text-body text-fg-secondary">Fill in what you know now. You can edit the title and notes after the meeting.</p>
      <p role="status" className="mt-2 text-body text-fg-secondary empty:hidden">
        {r.saved ? 'Your audio is saved. Tala is transcribing it now.' : ''}
      </p>

      <div className="mt-6 grid grid-cols-[minmax(0,1fr)_var(--spacing-aside)] gap-6">
        <section aria-label="Meeting details" className="flex flex-col gap-5 rounded-lg border bg-card p-5">
          <div className="flex flex-col gap-2">
            <Label htmlFor="title">Title</Label>
            <Input id="title" name="title" autoComplete="off" value={form.title} placeholder="Meeting" maxLength={200} onChange={(e) => r.update({ title: e.target.value })} />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="attendees">Attendees</Label>
            <Input
              name="attendees"
              autoComplete="off"
              id="attendees"
              value={form.attendees}
              placeholder="Maria Santos, Ken Ito"
              maxLength={2000}
              aria-describedby="attendees-help"
              onChange={(e) => r.update({ attendees: e.target.value })}
            />
            <p id="attendees-help" className="text-caption text-fg-muted">
              Tala uses these names in the summary, for example for action items. The transcript shows Me and Others.
            </p>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-2">
            <Label htmlFor="notes">Agenda and notes</Label>
            <Textarea id="notes" name="notes" autoComplete="off" value={form.notes} className="min-h-32 flex-1" maxLength={20000} onChange={(e) => r.update({ notes: e.target.value })} />
          </div>
        </section>

        <section aria-label="Record" className="sticky top-0 self-start rounded-lg border bg-card p-5">
          <div className="flex items-start gap-3 py-1.5">
            <Checkbox id="consent" checked={form.consent} onCheckedChange={(v) => r.update({ consent: v === true })} className="mt-px" />
            <Label htmlFor="consent" className="text-body font-normal">
              I&apos;ve told everyone in the meeting that it&apos;s being recorded
            </Label>
          </div>

          <div className="mt-6 flex flex-col items-center text-center">
            <RecordButton state={buttonState} aria-describedby="record-note" onClick={() => void r.start()} />
            <p id="record-note" className="mt-2 max-w-64 text-caption text-fg-muted">
              {recordNote(r)}
            </p>
          </div>

          {alerts.length > 0 ? <div className="mt-5 flex flex-col gap-3">{alerts}</div> : null}

          <div className="mt-5 border-t pt-5">
            <h2 className="text-body text-fg-secondary">Sound check</h2>
            <div className="mt-3 flex flex-col gap-4">
              <LevelMeter icon={micStatus === 'ok' ? Mic : MicOff} label="Your mic" deviceName={devices?.microphone.name ?? null} status={micStatus} level={r.levels.me} />
              <LevelMeter icon={Monitor} label="Computer audio" deviceName={devices?.computer_audio.name ?? null} status={computerStatus} level={r.levels.others} />
            </div>
            {quiet ? <p className="mt-4 text-caption text-fg-muted">No sound yet. Play a video or join your call to test it.</p> : null}
          </div>
        </section>
      </div>
    </div>
  )
}

function RecordingView({ r }: { r: Recorder }) {
  const { session, devices } = r
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle')
  const copyNotes = (): void => {
    navigator.clipboard.writeText(r.form.notes).then(
      () => setCopy('copied'),
      () => setCopy('failed')
    )
  }
  const stopping = r.phase === 'stopping'
  const micSilent = r.warnings.some((w) => w.code === 'MIC_SILENT')
  const tracks = { me: devices?.microphone, others: devices?.computer_audio }
  const meStatus: MeterStatus = micSilent ? 'silent' : (tracks.me?.state ?? 'ok')
  const othersStatus: MeterStatus = tracks.others?.state === 'not_found' ? 'not_found' : 'ok'
  const startedAt = session ? formatClock(session.startedAt) : ''
  const attendees = session?.attendees.trim()

  return (
    <div className="flex h-full flex-col">
      <div className="shrink-0 px-10 pt-10">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="min-w-0 break-words text-h1">{session?.title}</h1>
          <div role="status">
            {r.audioSaved ? (
              <Badge variant="neutral">
                <CircleCheck aria-hidden="true" />
                Audio saved
              </Badge>
            ) : stopping ? (
              <Badge variant="neutral">
                <Loader className="animate-spin" aria-hidden="true" />
                Saving audio
              </Badge>
            ) : (
              <Badge variant="recording">
                <Circle aria-hidden="true" />
                Recording
              </Badge>
            )}
          </div>
        </div>
        <p className="mt-1 break-words text-body text-fg-secondary">
          Started {startedAt}
          {attendees ? ` · ${attendees}` : ''}
        </p>

        {r.stopError ? (
          <div className="mt-6">
            <InlineAlert
              icon={TriangleAlert}
              title="Tala couldn't stop the recording"
              action={
                <AlertButton icon={RotateCw} onClick={() => void r.stop()}>
                  Try again
                </AlertButton>
              }
            >
              {r.stopError === 'offline' ? "Tala isn't answering. Try again in a moment." : r.stopError.message}
            </InlineAlert>
          </div>
        ) : null}

        {r.notesError ? (
          <div className="mt-6">
            <InlineAlert
              icon={TriangleAlert}
              title="Tala couldn't save your notes"
              action={
                <div className="flex flex-wrap gap-2">
                  <AlertButton icon={RotateCw} onClick={() => void r.retryNotes()}>
                    Try again
                  </AlertButton>
                  {r.audioSaved ? (
                    <>
                      <Button variant="outline" onClick={copyNotes}>
                        {copy === 'copied' ? 'Copied' : 'Copy notes'}
                      </Button>
                      <Button variant="ghost" onClick={() => void r.discardNotes()}>
                        Continue without saving
                      </Button>
                    </>
                  ) : null}
                </div>
              }
            >
              {r.audioSaved
                ? 'Your audio is saved, and your notes are still here. Copy them before you leave, or try again.'
                : 'Your notes are still here. Try again in a moment.'}
              {copy === 'failed' ? <span className="mt-1 block">Tala couldn't copy them. Select the notes below and press Ctrl+C.</span> : null}
            </InlineAlert>
          </div>
        ) : null}

        {micSilent && !stopping ? (
          <div className="mt-6">
            <InlineAlert
              icon={MicOff}
              title="Your mic is silent"
              action={
                <AlertButton icon={ExternalLink} onClick={() => openWindowsSettings('ms-settings:sound')}>
                  Open sound settings
                </AlertButton>
              }
            >
              Tala gets no sound at all from {tracks.me?.name ?? 'your microphone'}. Check the mute switch on your mic or headset. Recording continues, and computer
              audio is still saved.
            </InlineAlert>
          </div>
        ) : null}

        <section aria-label="Recording controls" className="mt-6 rounded-lg border bg-card p-6">
          <div className="flex flex-wrap items-center gap-x-10 gap-y-6">
            <div className="flex flex-col items-center text-center">
              {r.audioSaved ? (
                <span className="flex size-record-button items-center justify-center rounded-full bg-secondary">
                  <CircleCheck className="size-6 text-ok-text" aria-hidden="true" />
                </span>
              ) : (
                <RecordButton state={stopping ? 'stopping' : 'recording'} onClick={() => void r.stop()} />
              )}
              {!r.audioSaved && stopping ? <p className="mt-1 max-w-48 text-caption text-fg-muted">Saving the last seconds of audio</p> : null}
            </div>

            <div>
              <p className={cn('flex items-center gap-2 text-body', stopping ? 'text-fg-secondary' : 'text-rec-text')}>
                <span className={cn('size-2 rounded-full', stopping ? 'bg-fg-muted' : 'bg-rec')} aria-hidden="true" />
                {stopping ? 'Stopped' : 'Recording'}
              </p>
              <div role="timer" aria-label="Recording time" className="font-code text-display tabular-nums">
                {formatTimer(r.elapsedS)}
              </div>
              <p className="flex items-center gap-2 text-body-sm text-fg-secondary">
                <CircleCheck className="size-4 text-ok-text" aria-hidden="true" />
                Consent confirmed at {session ? formatClock(session.consentAt) : ''}
              </p>
            </div>

            <div className="flex min-w-64 flex-1 basis-64 flex-col gap-4">
              <LevelMeter icon={micSilent ? MicOff : Mic} label="Your mic" deviceName={tracks.me?.name ?? null} status={meStatus} level={stopping ? null : r.levels.me} />
              <LevelMeter icon={Monitor} label="Computer audio" deviceName={tracks.others?.name ?? null} status={othersStatus} level={stopping ? null : r.levels.others} />
            </div>
          </div>

          <div className="mt-6 border-t pt-6">
            <WhoTalking
              lanes={r.lanes}
              elapsedS={r.elapsedS}
              hint={r.audioSaved ? 'Both tracks are saved on this PC' : stopping ? 'Saving both tracks to this PC' : 'Me = your mic · Others = computer audio'}
            />
          </div>
        </section>
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-10 pb-6 pt-6">
        <Label htmlFor="live-notes">Notes</Label>
        <Textarea id="live-notes" name="notes" autoComplete="off" value={r.form.notes} className="min-h-16 flex-1" maxLength={20000} onChange={(e) => r.update({ notes: e.target.value })} />
      </div>
    </div>
  )
}

export function RecordScreen({ api, onOpenSettings = () => undefined, active = true, onStopped }: RecordScreenProps) {
  const r = useRecorder(api, active, onStopped)
  // Nothing until the backend says whether a recording is already running, so Ready never flashes.
  if (r.phase === 'loading') return <div className="h-full" aria-busy="true" />
  return r.phase === 'recording' || r.phase === 'stopping' ? <RecordingView r={r} /> : <ReadyView r={r} onOpenSettings={onOpenSettings} />
}
