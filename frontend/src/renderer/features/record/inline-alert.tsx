import type { ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { cn } from '@/lib/utils'

interface InlineAlertProps {
  icon: LucideIcon
  title: string
  children: ReactNode
  action?: ReactNode
  /** Amber is for a warning. Pale crimson is for a failure, like Summary failed. */
  tone?: 'warning' | 'danger'
}

/** The alert from the designs: an icon, a title, plain advice and at most one action. */
export function InlineAlert({ icon: Icon, title, children, action, tone = 'warning' }: InlineAlertProps) {
  const danger = tone === 'danger'
  return (
    <div role="alert" className={cn('flex gap-3 rounded-lg p-4', danger ? 'bg-(--color-danger-subtle-bg)' : 'bg-warn-subtle')}>
      <Icon className={cn('mt-0.5 size-5 shrink-0', danger ? 'text-(--color-danger-text)' : 'text-warn-text')} aria-hidden="true" />
      <div className="min-w-0">
        <p className={cn('text-label', danger ? 'text-(--color-danger-text)' : 'text-warn-text')}>{title}</p>
        <p className="mt-1 text-body">{children}</p>
        {action ? <div className="mt-3">{action}</div> : null}
      </div>
    </div>
  )
}
