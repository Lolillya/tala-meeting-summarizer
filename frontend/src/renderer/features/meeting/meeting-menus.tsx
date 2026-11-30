import type { ReactNode, RefObject } from 'react'
import { Download, Ellipsis, File, FileDown, FileText, FolderDown, FolderOpen, Pencil, ScrollText, Trash2 } from 'lucide-react'
import type { ExportChoice } from '@api'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { formatFolder } from '@/lib/format'

function Entry({ icon, title, note }: { icon: ReactNode; title: string; note: string }) {
  return (
    <>
      {icon}
      <span className="min-w-0">
        <span className="block">{title}</span>
        <span className="block text-caption break-words text-fg-secondary">{note}</span>
      </span>
    </>
  )
}

interface ExportMenuProps {
  /** Markdown, Word and PDF are written from the summary. */
  hasSummary: boolean
  /** Plain text needs a transcript. */
  hasTranscript: boolean
  folderPath: string
  open?: boolean
  onOpenChange?: (open: boolean) => void
  onExport: (choice: ExportChoice) => void
  onSaveToFolder: () => void
}

const NEEDS_SUMMARY = 'Needs a summary'

/** Export: four formats, and a copy into the meeting folder. An item whose source doesn't exist yet is disabled and says why. */
export function ExportMenu({ hasSummary, hasTranscript, folderPath, open, onOpenChange, onExport, onSaveToFolder }: ExportMenuProps) {
  const icon = (Icon: typeof File) => <Icon aria-hidden="true" />
  return (
    <DropdownMenu open={open} onOpenChange={onOpenChange}>
      <DropdownMenuTrigger asChild>
        <Button variant="outline">
          <Download aria-hidden="true" />
          Export
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="w-72">
        <DropdownMenuItem disabled={!hasSummary} onSelect={() => onExport('md')}>
          <Entry icon={icon(FileText)} title="Markdown (.md)" note={hasSummary ? 'For Notion, Obsidian or GitHub' : NEEDS_SUMMARY} />
        </DropdownMenuItem>
        <DropdownMenuItem disabled={!hasSummary} onSelect={() => onExport('docx')}>
          <Entry icon={icon(File)} title="Word document (.docx)" note={hasSummary ? 'Opens in Word or Google Docs' : NEEDS_SUMMARY} />
        </DropdownMenuItem>
        <DropdownMenuItem disabled={!hasSummary} onSelect={() => onExport('pdf')}>
          <Entry icon={icon(FileDown)} title="PDF" note={hasSummary ? 'To share as it is' : NEEDS_SUMMARY} />
        </DropdownMenuItem>
        <DropdownMenuItem disabled={!hasTranscript} onSelect={() => onExport('txt')}>
          <Entry icon={icon(ScrollText)} title="Plain text (.txt)" note={hasSummary ? 'Summary and transcript, no formatting' : 'Transcript, no formatting'} />
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={!hasSummary} onSelect={onSaveToFolder}>
          <Entry icon={icon(FolderDown)} title="Save to the meeting folder" note={hasSummary ? formatFolder(folderPath) : NEEDS_SUMMARY} />
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

interface MoreMenuProps {
  triggerRef: RefObject<HTMLButtonElement | null>
  open?: boolean
  onOpenChange?: (open: boolean) => void
  onOpenFolder: () => void
  onEdit: () => void
  onDelete: () => void
}

/** Open folder, Edit details and Delete meeting. (Regenerate summary has its own button on the summary.) */
export function MoreMenu({ triggerRef, open, onOpenChange, onOpenFolder, onEdit, onDelete }: MoreMenuProps) {
  return (
    <DropdownMenu open={open} onOpenChange={onOpenChange}>
      <DropdownMenuTrigger asChild>
        <Button ref={triggerRef} variant="ghost" size="icon" aria-label="More actions">
          <Ellipsis aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="w-52">
        <DropdownMenuItem onSelect={onOpenFolder}>
          <FolderOpen aria-hidden="true" />
          Open folder
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={onEdit}>
          <Pencil aria-hidden="true" />
          Edit details
        </DropdownMenuItem>
        <DropdownMenuItem destructive onSelect={onDelete}>
          <Trash2 aria-hidden="true" />
          Delete meeting
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
