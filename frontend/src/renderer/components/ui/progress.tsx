import type { ComponentProps } from 'react'
import { Progress as ProgressPrimitive } from 'radix-ui'
import { cn } from '@/lib/utils'

interface ProgressProps extends Omit<ComponentProps<typeof ProgressPrimitive.Root>, 'value'> {
  /** 0 to 100, or `null` for the indeterminate bar (work with no percentage, such as Claude writing). */
  value: number | null
  /** Indigo is for Tala at work; a failed step keeps its bar in crimson, so it never relies on colour alone. */
  tone?: 'working' | 'failed'
}

export function Progress({ value, tone = 'working', className, ...props }: ProgressProps) {
  return (
    <ProgressPrimitive.Root value={value} className={cn('h-1.5 overflow-hidden rounded-full bg-secondary', className)} {...props}>
      <ProgressPrimitive.Indicator
        className={cn(
          'h-full rounded-full',
          tone === 'failed' ? 'bg-(--color-danger-default)' : 'bg-live',
          // The moving segment stands still for people who ask for less motion.
          value === null ? 'w-1/3 animate-indeterminate motion-reduce:translate-x-full motion-reduce:animate-none' : 'transition-[width] duration-(--motion-duration-base)'
        )}
        style={value === null ? undefined : { width: `${Math.min(100, Math.max(0, value))}%` }}
      />
    </ProgressPrimitive.Root>
  )
}
