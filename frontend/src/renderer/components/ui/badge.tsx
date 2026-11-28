import type { ComponentProps } from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

// Status badges never squeeze: nowrap + flex none.
const badgeVariants = cva('inline-flex h-6 flex-none items-center gap-1 whitespace-nowrap rounded-full px-2 text-caption font-medium [&_svg]:size-3', {
  variants: {
    variant: {
      // The one loud status: only while recording.
      recording: 'bg-rec text-fg-on-accent',
      neutral: 'bg-secondary text-fg-secondary'
    }
  },
  defaultVariants: { variant: 'neutral' }
})

export function Badge({ className, variant, ...props }: ComponentProps<'span'> & VariantProps<typeof badgeVariants>) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />
}
