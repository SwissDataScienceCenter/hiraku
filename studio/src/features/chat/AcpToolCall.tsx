import {
  Brain, ChevronDown, CircleCheck, FileText, FlaskConical, Globe, LoaderCircle,
  Network, Pencil, Search, Settings, TerminalSquare, Trash2, Wrench, X,
} from 'lucide-react'
import { useState } from 'react'
import { Image as AssistantImage } from '@/components/assistant-ui/elements/image'
import { describeToolCall, toolActivityLabel, toolActivitySubject } from './tool-display'

type ToolCallProps = {
  toolName: string
  argsText: string
  args: unknown
  result?: unknown
  artifact?: unknown
  isError?: boolean
  status: { type: string }
}

export function AcpToolCall(part: ToolCallProps) {
  const details = describeToolCall(part)
  const output = details.output !== undefined ? details.output : details.content
  const [expanded, setExpanded] = useState(false)
  const outputImage = expanded ? findImageSource(output) : undefined
  const input = details.input
  const args = input && typeof input === 'object' ? input as Record<string, unknown> : {}
  const command = args.command ?? args.cmd
  const path = args.path ?? args.file_path ?? args.filePath
  const subject = toolActivitySubject(input)
  const status = String(details.status ?? (part.isError ? 'failed' : part.status.type)).toLowerCase()
  const failed = status.includes('fail') || part.isError === true
  const cancelled = status.includes('cancel')
  const complete = status.includes('complete') || status === 'idle'
  const Icon = typeof command === 'string' || details.kind === 'execute' ? TerminalSquare
    : details.kind === 'read' ? FileText
      : details.kind === 'edit' ? Pencil
        : details.kind === 'delete' ? Trash2
          : details.kind === 'search' ? Search
            : details.kind === 'fetch' ? Globe
              : details.kind === 'think' ? Brain
                : details.kind === 'switch_mode' ? Settings
                  : typeof path === 'string' ? FileText
                    : /job|submit|scientific/i.test(details.name) ? FlaskConical
                      : /mcp__/i.test(details.name) ? Network : Wrench
  const label = failed ? 'Failed' : cancelled ? 'Cancelled' : complete ? 'Completed'
    : status === 'requires_action' ? 'Requires action' : 'Running'

  return <details className="assistant-tool-call" onToggle={(event) => setExpanded(event.currentTarget.open)}>
    <summary>
      <span className="assistant-tool-call-icon"><Icon size={14} /></span>
      <span className="assistant-tool-call-name">{toolActivityLabel(details.name, details.kind)}</span>
      {subject && <span className="assistant-tool-call-preview" title={subject}>{subject}</span>}
      <span className={`assistant-tool-call-status ${failed ? 'failed' : complete ? 'complete' : 'running'}`} aria-label={label}>
        {failed || cancelled ? <X size={13} /> : complete ? <CircleCheck size={13} /> : <LoaderCircle size={13} className="spin" />}
      </span>
      <ChevronDown className="assistant-tool-call-chevron" size={14} />
    </summary>
    {expanded && <div className="assistant-tool-call-content">
      {details.title && <><strong>Operation</strong><pre>{details.title}</pre></>}
      <strong>Input</strong>
      <pre>{input === part.args ? part.argsText || JSON.stringify(input, null, 2) : JSON.stringify(input, null, 2)}</pre>
      {outputImage
        ? <><strong>Result</strong><AssistantImage type="image" image={outputImage} status={{ type: 'complete' }} /></>
        : output != null && <><strong>Result</strong><pre>{typeof output === 'string' ? output : JSON.stringify(output, null, 2)}</pre></>}
    </div>}
  </details>
}

function findImageSource(value: unknown, depth = 0): string | undefined {
  if (depth > 5 || !value) return undefined
  if (typeof value === 'string') {
    if (/^(data:image\/|https?:\/\/)/i.test(value)) return value
    const mimeType = value.startsWith('iVBORw0KGgo') ? 'image/png'
      : value.startsWith('/9j/') ? 'image/jpeg'
        : value.startsWith('R0lGOD') ? 'image/gif'
          : value.startsWith('UklGR') ? 'image/webp' : undefined
    return mimeType ? `data:${mimeType};base64,${value}` : undefined
  }
  if (Array.isArray(value)) return value.map((item) => findImageSource(item, depth + 1)).find(Boolean)
  if (typeof value !== 'object') return undefined
  const item = value as Record<string, unknown>
  const mimeType = item.mimeType ?? item.mime_type
  if (typeof item.data === 'string' && typeof mimeType === 'string' && mimeType.startsWith('image/')) {
    return item.data.startsWith('data:image/') ? item.data : `data:${mimeType};base64,${item.data}`
  }
  if (typeof item.image === 'string' && /^(data:image\/|https?:\/\/)/i.test(item.image)) return item.image
  if (typeof item.uri === 'string' && /^(data:image\/|https?:\/\/)/i.test(item.uri)) return item.uri
  for (const key of ['content', 'resource', 'result', 'value', 'output']) {
    const source = findImageSource(item[key], depth + 1)
    if (source) return source
  }
  return undefined
}
