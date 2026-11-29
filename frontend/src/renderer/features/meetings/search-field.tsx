import { Search, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

interface SearchFieldProps {
  value: string
  onChange: (value: string) => void
}

export function SearchField({ value, onChange }: SearchFieldProps) {
  return (
    <div role="search" className="relative w-full max-w-85">
      <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-secondary" aria-hidden="true" />
      <Input
        type="search"
        name="q"
        autoComplete="off"
        spellCheck={false}
        aria-label="Search meetings"
        placeholder="Search titles, notes and transcripts"
        value={value}
        className="h-8 pr-8 pl-9 [&::-webkit-search-cancel-button]:hidden"
        onChange={(e) => onChange(e.target.value)}
      />
      {value ? (
        <Button variant="ghost" size="icon" aria-label="Clear search" className="absolute top-0 right-0" onClick={() => onChange('')}>
          <X aria-hidden="true" />
        </Button>
      ) : null}
    </div>
  )
}
