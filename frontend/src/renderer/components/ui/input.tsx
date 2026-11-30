import type { ComponentProps } from 'react'
import { cn } from '@/lib/utils'

export function Input({ className, type = 'text', ...props }: ComponentProps<'input'>) {
  return (
    <input
      type={type}
      className={cn(
        'h-10 w-full min-w-0 rounded-md border border-input bg-card px-3 text-body text-foreground',
        'placeholder:text-fg-muted disabled:bg-secondary disabled:text-fg-disabled aria-invalid:border-(--color-danger-default)',
        className
      )}
      {...props}
    />
  )
}
