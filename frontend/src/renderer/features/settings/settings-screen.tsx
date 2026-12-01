import { useId, useRef, useState, type ReactNode } from 'react'
import { ChevronDown, CircleCheck, FolderOpen, Monitor, Moon, RotateCw, Sun, TriangleAlert } from 'lucide-react'
import type { SettingsApi } from '@api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { isThemePreference, type ThemePreference } from '@/lib/theme'
import { cn } from '@/lib/utils'
import { InlineAlert } from '../record/inline-alert'
import { AUTO_LANGUAGE, claudeLabel, formatMb, languageCode, languageValue, NAME_MAX, whisperLabel, type SettingsField } from './settings-model'
import { useSettings } from './use-settings'

interface SettingsScreenProps {
  api: SettingsApi
  theme: ThemePreference
  /** The theme is the app's, not the backend's: the app applies it and remembers it. */
  onThemeChange: (theme: ThemePreference) => void
}

function Section({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="grid gap-x-6 gap-y-3 border-t py-5 first:border-t-0 grid-cols-[calc(var(--spacing)*72)_minmax(0,1fr)]">
      <div>
        <h2 className="text-h3">{title}</h2>
        <p className="mt-1 max-w-60 text-body-sm text-fg-secondary">{description}</p>
      </div>
      <div className="min-w-0">{children}</div>
    </section>
  )
}

function Hint({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <p id={id} className="mt-2 text-caption text-fg-secondary">
      {children}
    </p>
  )
}

/** Why a save failed, under the field it belongs to. */
function FieldError({ id, message }: { id: string; message?: string }) {
  return message ? (
    <p id={id} role="alert" className="mt-2 text-caption text-(--color-danger-text)">
      {message}
    </p>
  ) : null
}

const KEY_STEPS = [
  'Press the Windows key and search for "Edit environment variables for your account".',
  'Under User variables, choose New. Name it ANTHROPIC_API_KEY and paste your Claude API key as the value.',
  'Choose OK, then close Tala and open it again.'
]

function ApiKeyRow({ keySet, waitingTitle }: { keySet: boolean; waitingTitle: string | null }) {
  const [open, setOpen] = useState(false)
  const stepsId = useId()
  return (
    <div className="mt-6">
      <div className="flex items-center gap-3">
        <span className="text-label">API key</span>
        {keySet ? (
          <Badge variant="done">
            <CircleCheck aria-hidden="true" />
            Found
          </Badge>
        ) : (
          <Badge variant="warning">
            <TriangleAlert aria-hidden="true" />
            Needs API key
          </Badge>
        )}
      </div>
      {keySet ? (
        <Hint>Read from the ANTHROPIC_API_KEY environment variable.</Hint>
      ) : (
        <>
          <p className="mt-2 text-body-sm text-fg-secondary">
            {waitingTitle ? `Summaries are paused: ${waitingTitle} is waiting. ` : 'Summaries are paused. '}
            Set ANTHROPIC_API_KEY in your Windows environment variables, then restart Tala. Tala never stores the key itself.
          </p>
          <Button variant="outline" className="mt-3" aria-expanded={open} aria-controls={stepsId} onClick={() => setOpen((o) => !o)}>
            <ChevronDown className={cn('transition-transform', open && 'rotate-180')} aria-hidden="true" />
            How to set it
          </Button>
          {open ? (
            <ol id={stepsId} className="mt-3 list-decimal space-y-1 pl-5 text-body-sm text-fg-secondary">
              {KEY_STEPS.map((step) => (
                <li key={step}>{step}</li>
              ))}
            </ol>
          ) : null}
        </>
      )}
    </div>
  )
}

export function SettingsScreen({ api, theme, onThemeChange }: SettingsScreenProps) {
  const s = useSettings(api)
  // What is typed in a text field, until it is saved. A failed save leaves it here.
  const [drafts, setDrafts] = useState<Partial<Record<'your_name' | 'output_folder', string>>>({})
  // The text of each field that has a save on its way, until it lands.
  const [pending, setPending] = useState<Partial<Record<'your_name' | 'output_folder', string>>>({})
  const folderInput = useRef<HTMLInputElement>(null)
  const ids = { name: useId(), nameHint: useId(), nameError: useId(), theme: useId(), whisper: useId(), whisperError: useId(), language: useId(), languageError: useId(), claude: useId(), claudeError: useId(), folder: useId(), folderError: useId() }

  if (s.load === 'offline') {
    return (
      <div className="h-full overflow-y-auto px-10 py-10">
        <InlineAlert
          icon={TriangleAlert}
          title="Tala isn't responding"
          action={
            <Button variant="outline" onClick={s.reload}>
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
  const { settings, options } = s
  if (!settings || !options) return <div className="h-full" aria-busy="true" />

  // The draft goes only when it is still what was sent: letters typed during a save stay.
  const dropDraft = (field: 'your_name' | 'output_folder', sent?: string): void =>
    setDrafts((d) => {
      if (sent !== undefined && d[field] !== sent) return d
      const next = { ...d }
      delete next[field]
      return next
    })
  const commitText = (field: 'your_name' | 'output_folder'): void => {
    const draft = drafts[field]
    if (draft === undefined) return
    const queued = pending[field]
    // While a save is on its way, the value to compare with is the one queued last, not the old saved one.
    if (queued === undefined && draft === settings[field]) return dropDraft(field)
    // Enter and then Tab commit the same text: it is already on its way, and the draft goes when the save lands.
    if (draft === queued) return
    setPending((p) => ({ ...p, [field]: draft }))
    void s.save({ [field]: draft }).then((ok) => {
      setPending((p) => {
        if (p[field] !== draft) return p
        const next = { ...p }
        delete next[field]
        return next
      })
      if (ok) dropDraft(field, draft)
    })
  }
  const textProps = (field: 'your_name' | 'output_folder') => ({
    value: drafts[field] ?? settings[field],
    'aria-invalid': s.errors[field] ? true : undefined,
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => {
      setDrafts((d) => ({ ...d, [field]: e.target.value }))
      s.clearError(field)
    },
    onBlur: () => commitText(field),
    onKeyDown: (e: React.KeyboardEvent) => {
      if (e.key === 'Enter') commitText(field)
    }
  })
  const changeFolder = async (): Promise<void> => {
    const picked = await window.tala?.pickFolder().catch(() => null)
    if (picked) {
      setDrafts((d) => ({ ...d, output_folder: picked }))
      s.clearError('output_folder')
      void s.save({ output_folder: picked }).then((ok) => ok && dropDraft('output_folder', picked))
    } else if (!window.tala) {
      folderInput.current?.focus()
      folderInput.current?.select()
    }
  }
  const selected = options.whisper_models.find((m) => m.name === settings.whisper_model)
  const invalid = (field: SettingsField) => (s.errors[field] ? true : undefined)

  return (
    <div className="h-full overflow-y-auto px-10 py-10">
      <div className="max-w-242">
        <h1 className="text-h1">Settings</h1>
        <p className="mt-1 text-body text-fg-secondary">Changes save as soon as you make them.</p>
        {/* Read out after each save. */}
        <p role="status" className="sr-only">
          {s.saved ? 'Saved' : ''}
        </p>

        <div className="mt-4">
          <Section title="You" description="How you appear in transcripts and summaries.">
            <Label htmlFor={ids.name} className="block">
              Your name
            </Label>
            <Input
              id={ids.name}
              className="mt-2 max-w-105"
              maxLength={NAME_MAX * 2}
              aria-describedby={`${ids.nameHint} ${ids.nameError}`}
              autoComplete="off"
              {...textProps('your_name')}
            />
            <FieldError id={ids.nameError} message={s.errors.your_name} />
            <Hint id={ids.nameHint}>Your mic is labelled Me in transcripts. Summaries use this name for your action items.</Hint>
          </Section>

          <Section title="Appearance" description="Light, dark, or the same as Windows.">
            <Label id={ids.theme}>Theme</Label>
            <div className="mt-2">
              <ToggleGroup
                type="single"
                aria-labelledby={ids.theme}
                value={theme}
                onValueChange={(value) => {
                  // Pressing the selected option again would clear it; one option is always chosen.
                  if (isThemePreference(value)) onThemeChange(value)
                }}
              >
                <ToggleGroupItem value="light">
                  <Sun className="mr-2 size-4" aria-hidden="true" />
                  Light
                </ToggleGroupItem>
                <ToggleGroupItem value="dark">
                  <Moon className="mr-2 size-4" aria-hidden="true" />
                  Dark
                </ToggleGroupItem>
                <ToggleGroupItem value="system">
                  <Monitor className="mr-2 size-4" aria-hidden="true" />
                  Match Windows
                </ToggleGroupItem>
              </ToggleGroup>
            </div>
            <Hint>Changes apply right away. Match Windows follows Settings › Personalization › Colors.</Hint>
          </Section>

          <Section title="Transcription" description="Runs on this PC with Whisper. Larger models are more accurate but slower.">
            <div className="grid grid-cols-2 gap-4">
              <div className="min-w-0">
                <Label htmlFor={ids.whisper}>Whisper model</Label>
                <Select value={settings.whisper_model} onValueChange={(value) => void s.save({ whisper_model: value })}>
                  <SelectTrigger id={ids.whisper} className="mt-2" aria-invalid={invalid('whisper_model')} aria-describedby={ids.whisperError}>
                    <SelectValue>{selected ? whisperLabel(selected) : settings.whisper_model}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {options.whisper_models.map((m) => (
                      <SelectItem key={m.name} value={m.name}>
                        {whisperLabel(m)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FieldError id={ids.whisperError} message={s.errors.whisper_model} />
              </div>
              <div className="min-w-0">
                <Label htmlFor={ids.language}>Language</Label>
                <Select value={languageValue(settings.language)} onValueChange={(value) => void s.save({ language: languageCode(value) })}>
                  <SelectTrigger id={ids.language} className="mt-2" aria-invalid={invalid('language')} aria-describedby={ids.languageError}>
                    <SelectValue>{options.languages.find((l) => l.code === settings.language)?.label ?? 'Detect automatically'}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {options.languages.map((l) => (
                      <SelectItem key={l.code ?? AUTO_LANGUAGE} value={languageValue(l.code)}>
                        {l.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <FieldError id={ids.languageError} message={s.errors.language} />
              </div>
            </div>
            {selected && !selected.ready ? <Hint>Not downloaded yet. Tala downloads it ({formatMb(selected.size_mb)}) the first time it transcribes.</Hint> : null}
          </Section>

          <Section title="Summary" description="Written by Claude from the transcript text. The audio never leaves this PC.">
            <Label htmlFor={ids.claude}>Claude model</Label>
            <Select value={settings.claude_model} onValueChange={(value) => void s.save({ claude_model: value })}>
              <SelectTrigger id={ids.claude} className="mt-2" aria-invalid={invalid('claude_model')} aria-describedby={ids.claudeError}>
                <SelectValue>{claudeLabel(options, settings.claude_model)}</SelectValue>
              </SelectTrigger>
              <SelectContent>
                {options.claude_models.map((m) => (
                  <SelectItem key={m.id} value={m.id}>
                    {m.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <FieldError id={ids.claudeError} message={s.errors.claude_model} />
            <ApiKeyRow keySet={settings.api_key_set} waitingTitle={s.waitingTitle} />
          </Section>

          <Section title="Storage" description="Where Tala saves audio, transcripts and summaries.">
            <Label htmlFor={ids.folder} className="block">
              Folder
            </Label>
            <div className="mt-2 flex gap-2">
              <Input id={ids.folder} ref={folderInput} aria-describedby={ids.folderError} autoComplete="off" {...textProps('output_folder')} />
              {/* Windows' folder picker; the chosen folder is saved like a typed one, and the backend checks it. Outside Electron, Change puts the cursor in the path. */}
              <Button variant="outline" size="lg" onClick={() => void changeFolder()}>
                <FolderOpen aria-hidden="true" />
                Change
              </Button>
            </div>
            <FieldError id={ids.folderError} message={s.errors.output_folder} />
          </Section>
        </div>
      </div>
    </div>
  )
}
