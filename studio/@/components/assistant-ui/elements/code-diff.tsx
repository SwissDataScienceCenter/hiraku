import type { HTMLAttributes } from 'react'
import { cn } from '@/lib/utils'

export type DiffLine = { kind: 'context' | 'added' | 'removed'; text: string }

export function CodeDiff({ filename, additions, deletions, lines, cycle, className, ...props }: {
  filename: string
  additions: number
  deletions: number
  lines: readonly DiffLine[]
  cycle: number
  className?: string
} & HTMLAttributes<HTMLElement>) {
  return <section className={cn('code-diff', className)} data-slot="code-diff" {...props}>
    <header className="code-diff-header"><code>{filename}</code><span className="code-diff-counts"><i>+{additions}</i><i>−{deletions}</i></span></header>
    <div className="code-diff-lines" key={cycle} role="list" aria-label={`Changes in ${filename}`}>
      {lines.map((line, index) => <div className={`code-diff-line ${line.kind}`} key={`${index}-${line.kind}`} role="listitem"><span aria-hidden="true">{line.kind === 'added' ? '+' : line.kind === 'removed' ? '−' : ' '}</span><code>{line.text || ' '}</code></div>)}
      {!lines.length && <div className="code-diff-empty">No textual changes</div>}
    </div>
  </section>
}
