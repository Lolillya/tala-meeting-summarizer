import type { ComponentProps } from 'react'
import { Tabs as TabsPrimitive } from 'radix-ui'
import { cn } from '@/lib/utils'

export const Tabs = TabsPrimitive.Root

export function TabsList({ className, ...props }: ComponentProps<typeof TabsPrimitive.List>) {
  return <TabsPrimitive.List className={cn('flex gap-1 border-b', className)} {...props} />
}

/** 32 px tall, with an ink underline on the open tab. */
export function TabsTrigger({ className, ...props }: ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      className={cn(
        '-mb-px inline-flex h-8 items-center border-b-2 border-transparent px-2 text-label whitespace-nowrap text-fg-secondary',
        'hover:text-foreground data-[state=active]:border-foreground data-[state=active]:text-foreground',
        className
      )}
      {...props}
    />
  )
}

export const TabsContent = TabsPrimitive.Content
