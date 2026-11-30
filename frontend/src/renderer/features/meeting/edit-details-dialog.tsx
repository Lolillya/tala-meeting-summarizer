import { useId, useRef, useState, type RefObject } from 'react'
import { Info } from 'lucide-react'
import type { MeetingDetail, MeetingEditPatch } from '@api'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'

/** The limits of contract section 4 (PATCH /meetings/{id}). */
const LIMITS = { title: 200, attendees: 2000, notes: 20000 } as const
type Field = keyof typeof LIMITS

interface EditDetailsDialogProps {
  meeting: Pick<MeetingDetail, 'title' | 'attendees' | 'notes'>
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Saves the changes. Resolves to an error message to show in the dialog, or `null` when they are saved. */
  onSave: (patch: MeetingEditPatch) => Promise<string | null>
  /** The button that opened the menu this came from. Focus goes back to it on close. */
  returnFocusTo?: RefObject<HTMLElement | null>
}

function errorsFor(values: Record<Field, string>): Partial<Record<Field, string>> {
  const errors: Partial<Record<Field, string>> = {}
  for (const field of Object.keys(LIMITS) as Field[]) {
    if (values[field].length > LIMITS[field]) errors[field] = `Use ${LIMITS[field].toLocaleString('en-US')} characters or fewer. This is ${values[field].length.toLocaleString('en-US')}.`
  }
  return errors
}

const LABELS: Record<Field, string> = { title: 'Title', attendees: 'Attendees', notes: 'Notes' }

/** The form inside the dialog. It mounts when the dialog opens, so it always starts from the saved details. */
function EditForm({ meeting, onSave, onDone, busy, onBusy }: { meeting: EditDetailsDialogProps['meeting']; onSave: EditDetailsDialogProps['onSave']; onDone: () => void; busy: boolean; onBusy: (busy: boolean) => void }) {
  const [values, setValues] = useState<Record<Field, string>>({ title: meeting.title, attendees: meeting.attendees, notes: meeting.notes })
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({})
  const [saveError, setSaveError] = useState<string | null>(null)
  const ids = { title: useId(), attendees: useId(), notes: useId() }
  const titleRef = useRef<HTMLInputElement>(null)
  const attendeesRef = useRef<HTMLTextAreaElement>(null)
  const notesRef = useRef<HTMLTextAreaElement>(null)

  const change = (field: Field, value: string): void => {
    setValues((v) => ({ ...v, [field]: value }))
    setErrors((e) => ({ ...e, [field]: undefined }))
    setSaveError(null)
  }

  const submit = async (): Promise<void> => {
    const found = errorsFor(values)
    setErrors(found)
    const first = (Object.keys(LIMITS) as Field[]).find((f) => found[f])
    if (first) {
      ;(first === 'title' ? titleRef : first === 'attendees' ? attendeesRef : notesRef).current?.focus()
      return
    }
    const patch: MeetingEditPatch = {}
    if (values.title.trim() !== meeting.title) patch.title = values.title.trim()
    if (values.attendees.trim() !== meeting.attendees) patch.attendees = values.attendees.trim()
    if (values.notes !== meeting.notes) patch.notes = values.notes
    if (Object.keys(patch).length === 0) return onDone()
    onBusy(true)
    const message = await onSave(patch)
    onBusy(false)
    // A failed save keeps everything the user typed.
    if (message !== null) setSaveError(message)
    else onDone()
  }

  const invalid = (field: Field): { 'aria-invalid': true; 'aria-describedby': string } | Record<string, never> =>
    errors[field] ? { 'aria-invalid': true, 'aria-describedby': `${ids[field]}-error` } : {}
  const error = (field: Field) =>
    errors[field] ? (
      <p id={`${ids[field]}-error`} className="mt-1 text-caption text-(--color-danger-text)">
        {errors[field]}
      </p>
    ) : null

  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      <div className="mt-4 flex flex-col gap-4">
        <div>
          <Label htmlFor={ids.title}>{LABELS.title}</Label>
          <Input id={ids.title} name="title" autoComplete="off" ref={titleRef} className="mt-1" placeholder="Meeting" value={values.title} disabled={busy} onChange={(e) => change('title', e.target.value)} {...invalid('title')} />
          {error('title')}
        </div>
        <div>
          <Label htmlFor={ids.attendees}>{LABELS.attendees}</Label>
          <Textarea id={ids.attendees} name="attendees" autoComplete="off" ref={attendeesRef} rows={2} className="mt-1" value={values.attendees} disabled={busy} onChange={(e) => change('attendees', e.target.value)} {...invalid('attendees')} />
          {error('attendees')}
        </div>
        <div>
          <Label htmlFor={ids.notes}>{LABELS.notes}</Label>
          <Textarea id={ids.notes} name="notes" autoComplete="off" ref={notesRef} rows={4} className="mt-1" value={values.notes} disabled={busy} onChange={(e) => change('notes', e.target.value)} {...invalid('notes')} />
          {error('notes')}
        </div>
        <p className="flex gap-2 text-caption text-fg-secondary">
          <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          Changing these doesn't change the summary. Use Regenerate summary to update it.
        </p>
      </div>
      {saveError ? (
        <p role="alert" className="mt-3 text-body text-(--color-danger-text)">
          {saveError}
        </p>
      ) : null}
      <DialogFooter>
        <DialogClose asChild>
          <Button variant="outline" disabled={busy}>
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" disabled={busy}>
          Save changes
        </Button>
      </DialogFooter>
    </form>
  )
}

/** The Edit details dialog from the designs. The summary stays as it is: the note says how to update it. */
export function EditDetailsDialog({ meeting, open, onOpenChange, onSave, returnFocusTo }: EditDetailsDialogProps) {
  // While a save is running, Escape and a click outside do nothing, so a failed save can still show its error and keep the typing.
  const [busy, setBusy] = useState(false)
  return (
    <Dialog open={open} onOpenChange={(next) => (busy ? undefined : onOpenChange(next))}>
      <DialogContent
        className="max-w-120"
        onCloseAutoFocus={(event) => {
          const opener = returnFocusTo?.current
          if (opener?.isConnected) {
            event.preventDefault()
            opener.focus()
          }
        }}
      >
        <DialogTitle>Edit meeting details</DialogTitle>
        <DialogDescription className="sr-only">Change the title, attendees and notes of this meeting.</DialogDescription>
        <EditForm meeting={meeting} onSave={onSave} onDone={() => onOpenChange(false)} busy={busy} onBusy={setBusy} />
      </DialogContent>
    </Dialog>
  )
}
