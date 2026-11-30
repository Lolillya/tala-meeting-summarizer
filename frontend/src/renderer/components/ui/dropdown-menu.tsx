import type { ComponentProps } from 'react'
import { DropdownMenu as DropdownMenuPrimitive } from 'radix-ui'
import { cn } from '@/lib/utils'

export const DropdownMenu = DropdownMenuPrimitive.Root
export const DropdownMenuTrigger = DropdownMenuPrimitive.Trigger

export function DropdownMenuContent({ className, sideOffset = 4, align = 'end', ...props }: ComponentProps<typeof DropdownMenuPrimitive.Content>) {
  return (
    <DropdownMenuPrimitive.Portal>
      <DropdownMenuPrimitive.Content
        sideOffset={sideOffset}
        align={align}
        className={cn('z-50 min-w-48 rounded-lg border bg-popover p-1 text-popover-foreground shadow-(--shadow-md)', className)}
        {...props}
      />
    </DropdownMenuPrimitive.Portal>
  )
}

interface ItemProps extends ComponentProps<typeof DropdownMenuPrimitive.Item> {
  /** Crimson-rose, for the one destructive item. */
  destructive?: boolean
}

export function DropdownMenuItem({ className, destructive, ...props }: ItemProps) {
  return (
    <DropdownMenuPrimitive.Item
      className={cn(
        'flex min-h-8 cursor-default items-start gap-3 rounded-md px-3 py-1.5 text-body outline-none',
        'data-[highlighted]:bg-accent data-[disabled]:pointer-events-none data-[disabled]:text-fg-disabled [&_svg]:mt-0.5 [&_svg]:size-4 [&_svg]:shrink-0',
        destructive ? 'text-(--color-danger-text)' : 'text-foreground',
        className
      )}
      {...props}
    />
  )
}

export function DropdownMenuSeparator({ className, ...props }: ComponentProps<typeof DropdownMenuPrimitive.Separator>) {
  return <DropdownMenuPrimitive.Separator className={cn('-mx-1 my-1 h-px bg-border', className)} {...props} />
}
