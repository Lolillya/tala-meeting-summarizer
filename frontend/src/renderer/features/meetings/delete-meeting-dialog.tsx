import { useState, type RefObject } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'

interface DeleteMeetingDialogProps {
  title: string
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Deletes the meeting. Resolves to an error message to show in the dialog, or `null` when it is gone. */
  onConfirm: () => Promise<string | null>
  /** The button that opened the dialog. Focus goes back to it on close, since the dialog has no trigger of its own. */
  returnFocusTo?: RefObject<HTMLElement | null>
}

/** The confirmation from the designs. It names what goes and says it can't be undone. */
export function DeleteMeetingDialog({ title, open, onOpenChange, onConfirm, returnFocusTo }: DeleteMeetingDialogProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const confirm = async (): Promise<void> => {
    setBusy(true)
    setError(null)
    const message = await onConfirm()
    setBusy(false)
    if (message !== null) setError(message)
    else onOpenChange(false)
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (busy) return
        setError(null)
        onOpenChange(next)
      }}
    >
      <DialogContent
        onCloseAutoFocus={(event) => {
          // After a confirmed delete the opener is gone with its screen, so there is nothing to focus.
          const opener = returnFocusTo?.current
          if (opener?.isConnected) {
            event.preventDefault()
            opener.focus()
          }
        }}
      >
        <DialogTitle>Delete “{title}”?</DialogTitle>
        <DialogDescription>Tala removes its audio, transcript and summary from this PC. This can't be undone.</DialogDescription>
        {error ? (
          <p role="alert" className="mt-3 text-body text-(--color-danger-text)">
            {error}
          </p>
        ) : null}
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline" disabled={busy}>
              Cancel
            </Button>
          </DialogClose>
          <Button variant="destructive" disabled={busy} onClick={() => void confirm()}>
            Delete meeting
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
