import type { ComponentProps } from 'react'
import { cn } from '@/lib/utils'

export function Textarea({ className, ...props }: ComponentProps<'textarea'>) {
  return (
    <textarea
      className={cn(
        'w-full min-w-0 resize-none rounded-md border border-input bg-card px-3 py-2 text-body text-foreground',
        'placeholder:text-fg-muted disabled:bg-secondary disabled:text-fg-disabled aria-invalid:border-(--color-danger-default)',
        className
      )}
      {...props}
    />
  )
}
