import type { ComponentProps } from 'react'
import { Loader } from 'lucide-react'
import { cn } from '@/lib/utils'

export type RecordButtonState = 'idle' | 'disabled' | 'recording' | 'stopping'

const LABELS: Record<RecordButtonState, string> = {
  idle: 'Start recording',
  disabled: 'Start recording',
  recording: 'Stop recording',
  stopping: 'Stopping…'
}

interface RecordButtonProps extends Omit<ComponentProps<'button'>, 'children' | 'disabled'> {
  state: RecordButtonState
}

/** The one big button. Red only while it is recording or about to; grey when it can't start yet. */
export function RecordButton({ state, className, ...props }: RecordButtonProps) {
  const off = state === 'disabled' || state === 'stopping'
  return (
    <button type="button" disabled={off} aria-busy={state === 'stopping'} className={cn('group flex flex-col items-center gap-3 rounded-lg p-1', className)} {...props}>
      <span
        className={cn(
          'flex size-record-button items-center justify-center rounded-full transition-colors duration-(--motion-duration-base)',
          state === 'disabled' && 'border border-input bg-secondary',
          state === 'idle' && 'bg-rec group-hover:bg-rec-hover',
          state === 'recording' && 'bg-rec group-hover:bg-rec-hover',
          state === 'stopping' && 'bg-rec-hover'
        )}
      >
        {state === 'stopping' ? (
          <Loader className="size-6 animate-spin text-fg-on-accent" aria-hidden="true" />
        ) : state === 'recording' ? (
          <span className="size-6 rounded-sm bg-fg-on-accent" />
        ) : (
          <span className={cn('size-6 rounded-full', state === 'disabled' ? 'bg-fg-disabled' : 'bg-fg-on-accent')} />
        )}
      </span>
      <span className={cn('text-label', state === 'disabled' ? 'text-fg-muted' : 'text-foreground')}>{LABELS[state]}</span>
    </button>
  )
}
