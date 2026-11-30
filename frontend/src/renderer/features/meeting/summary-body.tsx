import { Fragment } from 'react'
import { cn } from '@/lib/utils'
import { parseSummary } from './meeting-model'

/** `**bold**` is the only inline Markdown the summary uses (timestamps in the discussion notes). */
function Inline({ text }: { text: string }) {
  return (
    <>
      {text.split(/(\*\*[^*]+\*\*)/).map((part, i) =>
        part.startsWith('**') && part.endsWith('**') && part.length > 4 ? <strong key={i} className="font-medium tabular-nums">{part.slice(2, -2)}</strong> : <Fragment key={i}>{part}</Fragment>
      )}
    </>
  )
}

/** A blank owner or due date is shown as the summary wrote it ("Unassigned", "Not stated"), muted. Nothing is filled in. */
const isBlank = (cell: string): boolean => cell === 'Unassigned' || cell === 'Not stated'

/** The summary exactly as the backend wrote it: headings, paragraphs, lists and the action-item table. */
export function SummaryBody({ markdown }: { markdown: string }) {
  return (
    <div className="flex flex-col gap-4">
      {parseSummary(markdown).map((block, i) => {
        switch (block.type) {
          case 'heading':
            return (
              <h3 key={i} className="mt-4 text-h3 first:mt-0">
                {block.text}
              </h3>
            )
          case 'paragraph':
            return (
              <p key={i} className="text-body-lg">
                <Inline text={block.text} />
              </p>
            )
          case 'list':
            return (
              <ul key={i} className="flex list-disc flex-col gap-2 pl-5 text-body-lg marker:text-fg-muted">
                {block.items.map((item, j) => (
                  <li key={j}>
                    <Inline text={item} />
                  </li>
                ))}
              </ul>
            )
          case 'table':
            return (
              <table key={i} className="w-full table-fixed text-body">
                <thead>
                  <tr className="border-b text-left text-caption text-fg-secondary">
                    {block.header.map((h, j) => (
                      <th key={j} scope="col" className={cn('py-1 pr-3 font-normal', j === 0 ? 'w-1/2' : 'w-1/4')}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {block.rows.map((row, r) => (
                    <tr key={r} className="border-b border-line-subtle">
                      {row.map((cell, j) => (
                        <td key={j} className={cn('py-2.5 pr-3 align-top break-words', j > 0 && isBlank(cell) && 'text-fg-muted')}>
                          {cell}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            )
        }
      })}
    </div>
  )
}
