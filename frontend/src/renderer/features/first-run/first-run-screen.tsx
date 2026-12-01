import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, FileText, FolderOpen, HardDrive, RotateCw, ShieldCheck, TriangleAlert } from 'lucide-react'
import type { FirstRunStep, SettingsApi } from '@api'
import { TalaMark } from '@/components/tala-mark'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { InlineAlert } from '../record/inline-alert'
import { saveFailure, validatePatch, type FieldErrors } from '../settings/settings-model'
import { SetupCheck } from './setup-check'

interface FirstRunProps {
  api: SettingsApi
  initialStep?: FirstRunStep
  /** Finish setup: the app remembers it and opens the Record screen. */
  onFinish: () => void
}

const STEPS: FirstRunStep[] = ['welcome', 'about', 'check']

function Card({ step, children }: { step: FirstRunStep; children: ReactNode }) {
  const number = STEPS.indexOf(step) + 1
  return (
    <div className="rounded-xl border bg-card p-9">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-2">
          <TalaMark className="h-3.5 w-5 shrink-0" />
          <span className="text-h3">Tala</span>
        </div>
        <span className="text-caption whitespace-nowrap text-fg-secondary tabular-nums">
          Setup · {number} of {STEPS.length}
        </span>
      </div>
      <Progress className="mt-4" value={(number / STEPS.length) * 100} aria-label={`Setup, step ${number} of ${STEPS.length}`} />
      {children}
    </div>
  )
}

const PROMISES = [
  { icon: HardDrive, text: 'Audio and transcripts stay on this PC.' },
  { icon: ShieldCheck, text: 'Before every recording, you confirm that everyone knows.' },
  { icon: FileText, text: 'Only the transcript text goes to Claude to write the summary.' }
]

function Welcome({ onNext }: { onNext: () => void }) {
  return (
    <>
      <h1 tabIndex={-1} className="mt-8 text-h1 outline-none">Welcome to Tala</h1>
      <p className="mt-5 text-body-lg text-fg-secondary">Tala records your meetings, writes the transcript on this PC and turns it into a summary you can share.</p>
      <ul className="mt-5 flex flex-col gap-3">
        {PROMISES.map(({ icon: Icon, text }) => (
          <li key={text} className="flex items-start gap-3 text-body">
            <Icon className="mt-0.5 size-4 shrink-0 text-fg-secondary" aria-hidden="true" />
            {text}
          </li>
        ))}
      </ul>
      <div className="mt-8 flex justify-end">
        <Button size="lg" onClick={onNext}>
          Get started
        </Button>
      </div>
    </>
  )
}

function FieldError({ id, message }: { id: string; message?: string }) {
  return message ? (
    <p id={id} role="alert" className="mt-2 text-caption text-(--color-danger-text)">
      {message}
    </p>
  ) : null
}

function AboutYou({ api, onBack, onNext }: { api: SettingsApi; onBack: () => void; onNext: () => void }) {
  const [name, setName] = useState<string | null>(null)
  const [folder, setFolder] = useState('')
  const [errors, setErrors] = useState<FieldErrors>({})
  const [offline, setOffline] = useState(false)
  // A failure that belongs to no field (a settings file in use, a full disk, Tala not answering).
  const [problem, setProblem] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [reloads, setReloads] = useState(0)
  // Which part to put the cursor on after a failed Continue; `n` makes a repeat failure move it again.
  const [focusOn, setFocusOn] = useState<{ target: 'name' | 'folder' | 'problem'; n: number } | null>(null)
  const nameInput = useRef<HTMLInputElement>(null)
  const folderInput = useRef<HTMLInputElement>(null)
  const problemBox = useRef<HTMLDivElement>(null)
  const ids = { name: useId(), nameHint: useId(), nameError: useId(), folder: useId(), folderError: useId() }

  useEffect(() => {
    let cancelled = false
    api.getSettings().then(
      (s) => {
        if (cancelled) return
        setName(s.your_name)
        setFolder(s.output_folder)
        setOffline(false)
      },
      () => {
        if (!cancelled) setOffline(true)
      }
    )
    return () => {
      cancelled = true
    }
  }, [api, reloads])

  useEffect(() => {
    if (!focusOn) return
    const box = { name: nameInput, folder: folderInput, problem: problemBox }[focusOn.target]
    box.current?.focus()
  }, [focusOn])

  const fail = (fields: FieldErrors, message: string | null): void => {
    setErrors(fields)
    setProblem(message)
    const target = fields.your_name ? 'name' : fields.output_folder ? 'folder' : 'problem'
    setFocusOn((f) => ({ target, n: (f?.n ?? 0) + 1 }))
  }

  const next = async (): Promise<void> => {
    if (saving) return
    const patch = { your_name: name ?? '', output_folder: folder }
    const invalid = validatePatch(patch)
    setProblem(null)
    if (Object.keys(invalid).length > 0) return fail(invalid, null)
    setErrors({})
    setSaving(true)
    try {
      await api.patchSettings(patch)
      onNext()
    } catch (error) {
      // What was typed stays, with the reason where it belongs.
      const { fields, message } = saveFailure(error)
      fail(fields, message)
    } finally {
      setSaving(false)
    }
  }

  // Same as Settings: Windows' folder picker in Tala; outside Electron, put the cursor in the path.
  const changeFolder = async (): Promise<void> => {
    const picked = await window.tala?.pickFolder().catch(() => null)
    if (picked) {
      setFolder(picked)
      setErrors((e) => ({ ...e, output_folder: undefined }))
    } else if (!window.tala) {
      folderInput.current?.focus()
      folderInput.current?.select()
    }
  }

  return (
    <>
      <h1 tabIndex={-1} className="mt-8 text-h2 outline-none">About you</h1>
      {offline ? (
        <div className="mt-5">
          <InlineAlert
            icon={TriangleAlert}
            title="Tala isn't responding"
            action={
              <Button variant="outline" onClick={() => setReloads((n) => n + 1)}>
                <RotateCw aria-hidden="true" />
                Try again
              </Button>
            }
          >
            Close Tala and open it again. Nothing has been recorded.
          </InlineAlert>
        </div>
      ) : name === null ? (
        <div className="h-52" aria-busy="true" />
      ) : (
        <form
          className="mt-5"
          onSubmit={(e) => {
            e.preventDefault()
            void next()
          }}
        >
          <Label htmlFor={ids.name} className="block">
            Your name
          </Label>
          <Input
            id={ids.name}
            ref={nameInput}
            className="mt-2"
            value={name}
            autoComplete="off"
            aria-invalid={errors.your_name ? true : undefined}
            aria-describedby={`${ids.nameHint} ${ids.nameError}`}
            onChange={(e) => setName(e.target.value)}
          />
          <FieldError id={ids.nameError} message={errors.your_name} />
          <p id={ids.nameHint} className="mt-2 text-caption text-fg-secondary">
            Your mic is labelled Me in transcripts. Summaries use this name for your action items.
          </p>

          <Label htmlFor={ids.folder} className="mt-5 block">
            Save meetings to
          </Label>
          <div className="mt-2 flex gap-2">
            <Input
              id={ids.folder}
              ref={folderInput}
              value={folder}
              autoComplete="off"
              aria-invalid={errors.output_folder ? true : undefined}
              aria-describedby={ids.folderError}
              onChange={(e) => setFolder(e.target.value)}
            />
            <Button variant="outline" size="lg" onClick={() => void changeFolder()}>
              <FolderOpen aria-hidden="true" />
              Change
            </Button>
          </div>
          <FieldError id={ids.folderError} message={errors.output_folder} />

          {problem ? (
            <div ref={problemBox} tabIndex={-1} className="mt-5 outline-none">
              <InlineAlert icon={TriangleAlert} title="Tala couldn't save these">
                {problem}
              </InlineAlert>
            </div>
          ) : null}

          <div className="mt-8 flex items-center justify-between">
            {/* Back would leave a save that is still on its way, and then Continue would move on anyway. */}
            <Button variant="ghost" size="lg" disabled={saving} onClick={onBack}>
              <ArrowLeft aria-hidden="true" />
              Back
            </Button>
            <Button type="submit" size="lg" disabled={saving}>
              {saving ? 'Saving…' : 'Continue'}
            </Button>
          </div>
        </form>
      )}
    </>
  )
}

export function FirstRun({ api, initialStep = 'welcome', onFinish }: FirstRunProps) {
  const [step, setStep] = useState<FirstRunStep>(initialStep)
  const heading = useRef<HTMLDivElement>(null)

  // A new step starts at its own heading, so a keyboard or screen reader user isn't left on a button that is gone.
  const first = useRef(true)
  useEffect(() => {
    if (first.current) first.current = false
    else heading.current?.querySelector('h1')?.focus()
  }, [step])

  return (
    <div className="flex h-full overflow-y-auto bg-background px-6 py-10">
      {/* m-auto centres the card, and lets it scroll from the top when the window is short. */}
      <div ref={heading} className="m-auto w-full max-w-130">
        <Card step={step}>
          {step === 'welcome' ? <Welcome onNext={() => setStep('about')} /> : null}
          {step === 'about' ? <AboutYou api={api} onBack={() => setStep('welcome')} onNext={() => setStep('check')} /> : null}
          {step === 'check' ? (
            <>
              <h1 tabIndex={-1} className="mt-8 text-h2 outline-none">Check your setup</h1>
              <p className="mt-5 text-body text-fg-secondary">Tala checked these on this PC. Nothing has been recorded yet.</p>
              <div className="mt-4">
                <SetupCheck api={api} />
              </div>
              <div className="mt-6 flex items-center justify-between">
                <Button variant="ghost" size="lg" onClick={() => setStep('about')}>
                  <ArrowLeft aria-hidden="true" />
                  Back
                </Button>
                <Button size="lg" onClick={onFinish}>
                  Finish setup
                </Button>
              </div>
            </>
          ) : null}
        </Card>
      </div>
    </div>
  )
}
