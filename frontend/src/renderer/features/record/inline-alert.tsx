import type { ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'

interface InlineAlertProps {
  icon: LucideIcon
  title: string
  children: ReactNode
  action?: ReactNode
}

/** The warning alert from the designs: amber, an icon, a title, plain advice and at most one action. */
export function InlineAlert({ icon: Icon, title, children, action }: InlineAlertProps) {
  return (
    <div role="alert" className="flex gap-3 rounded-lg bg-warn-subtle p-4">
      <Icon className="mt-0.5 size-5 shrink-0 text-warn-text" aria-hidden="true" />
      <div className="min-w-0">
        <p className="text-label text-warn-text">{title}</p>
        <p className="mt-1 text-body">{children}</p>
        {action ? <div className="mt-3">{action}</div> : null}
      </div>
    </div>
  )
}
