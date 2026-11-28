import type { ComponentProps } from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

export const buttonVariants = cva(
  'inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-md text-label ' +
    'transition-colors duration-(--motion-duration-fast) ease-(--motion-easing-standard) ' +
    'disabled:pointer-events-none disabled:text-fg-disabled [&_svg]:size-4 [&_svg]:shrink-0',
  {
    variants: {
      variant: {
        default: 'bg-primary text-primary-foreground hover:bg-(--color-primary-hover) active:bg-(--color-primary-pressed) disabled:bg-secondary',
        secondary: 'bg-secondary text-secondary-foreground hover:bg-accent active:bg-pressed',
        outline: 'border border-input bg-card text-foreground hover:bg-accent active:bg-pressed disabled:bg-secondary',
        ghost: 'text-foreground hover:bg-accent active:bg-pressed',
        destructive: 'bg-destructive text-fg-on-accent hover:bg-(--color-danger-hover) active:bg-(--color-danger-pressed)'
      },
      size: { default: 'h-8 px-3', lg: 'h-10 px-4', icon: 'size-8' }
    },
    defaultVariants: { variant: 'default', size: 'default' }
  }
)

export function Button({ className, variant, size, ...props }: ComponentProps<'button'> & VariantProps<typeof buttonVariants>) {
  return <button type="button" className={cn(buttonVariants({ variant, size }), className)} {...props} />
}
