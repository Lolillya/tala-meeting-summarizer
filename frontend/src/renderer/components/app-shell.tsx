import type { ReactNode } from 'react'
import { HardDrive, List, Mic, Settings, type LucideIcon } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { TalaMark } from '@/components/tala-mark'

export type View = 'record' | 'meetings' | 'settings'

interface NavItemProps {
  icon: LucideIcon
  label: string
  active?: boolean
  onClick?: () => void
}

// Below 1100 px the label hides and the tooltip carries the name (the 56 px icon rail).
function NavItem({ icon: Icon, label, active, onClick }: NavItemProps) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          aria-current={active ? 'page' : undefined}
          onClick={onClick}
          className={cn(
            'flex h-8 w-full items-center justify-center gap-3 rounded-md text-body text-fg-secondary hover:bg-accent wide:justify-start wide:px-3',
            active && 'bg-pressed text-foreground hover:bg-pressed'
          )}
        >
          <Icon className="size-4 shrink-0" aria-hidden="true" />
          <span className="hidden wide:inline">{label}</span>
        </button>
      </TooltipTrigger>
      <TooltipContent side="right" className="wide:hidden">
        {label}
      </TooltipContent>
    </Tooltip>
  )
}

export function AppShell({ view, onNavigate, children }: { view: View; onNavigate: (view: View) => void; children: ReactNode }) {
  return (
    <TooltipProvider delayDuration={300}>
      <div className="flex h-full bg-background text-foreground">
        <nav aria-label="Main" className="flex w-rail shrink-0 flex-col border-r border-sidebar-border bg-sidebar px-2 py-4 wide:w-sidebar wide:px-3">
          <div className="mb-6 flex h-8 items-center justify-center gap-2 wide:justify-start wide:px-3">
            <TalaMark className="h-3.5 w-5 shrink-0" />
            <span className="hidden text-h3 wide:inline">Tala</span>
          </div>
          <div className="flex flex-col gap-1">
            <NavItem icon={Mic} label="New recording" active={view === 'record'} onClick={() => onNavigate('record')} />
            <NavItem icon={List} label="Meetings" active={view === 'meetings'} onClick={() => onNavigate('meetings')} />
          </div>
          <div className="mt-auto flex flex-col gap-2">
            <NavItem icon={Settings} label="Settings" active={view === 'settings'} onClick={() => onNavigate('settings')} />
            <p className="hidden items-center gap-2 px-3 text-caption text-fg-muted wide:flex">
              <HardDrive className="size-4 shrink-0" aria-hidden="true" />
              Audio stays on this PC
            </p>
          </div>
        </nav>
        <main className="min-w-0 flex-1">{children}</main>
      </div>
    </TooltipProvider>
  )
}
