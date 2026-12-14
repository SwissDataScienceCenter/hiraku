import { lazy, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import {
  ActionBarMorePrimitive, AuiIf, AssistantRuntimeProvider, AttachmentPrimitive, ComposerPrimitive,
  ActionBarPrimitive, MessagePrimitive, ThreadPrimitive, useAuiState, useExternalStoreRuntime,
  CompositeAttachmentAdapter, SimpleImageAttachmentAdapter, SimpleTextAttachmentAdapter,
  type AppendMessage, type ThreadMessageLike, type TextMessagePartComponent, type ToolCallMessagePart,
  type TriggerAdapter, type TriggerItem, type AttachmentAdapter, type CompleteAttachment, type PendingAttachment,
} from '@assistant-ui/react'
import {
  Activity, ArrowDown, ChevronDown, CircleCheck, CircleStop, Copy, FileText, FlaskConical,
  LoaderCircle, MoreHorizontal, Network, Paperclip, Send, TerminalSquare, Wrench, X,
} from 'lucide-react'
import SessionStatus from '@/components/SessionStatus'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { projectKeys } from '@/features/projects/queries'
import { appendSessionEvent, isElicitationRequest, isPermissionRequest, permissionOptions, replaySessionEvents } from './event-projection'
import type { PromptAttachment, SessionConfigOption, SessionEvent, SessionEventPayload, StoredChatMessage } from './types'
import { chatSuggestions } from '@/lib/chat-suggestions'
import modelIcon from '@/lib/model-icon'
import { agentName } from '@/lib/agent-name'
import { cn } from '@/lib/utils'
import MarkdownContent from '@/components/MarkdownContent'
import SessionInspectorContext from '@/pages/SessionInspectorContext'
import { StreamingText } from '../../../@/components/assistant-ui/elements/streaming-text'
import { TypingIndicator } from '../../../@/components/assistant-ui/elements/typing-indicator'
import { ErrorState } from '../../../@/components/assistant-ui/elements/error-state'
import { AgentPlan } from '../../../@/components/assistant-ui/elements/agent-plan'
import { ToolTimeline } from '../../../@/components/assistant-ui/elements/tool-timeline'
import { ToolGroup } from '../../../@/components/assistant-ui/elements/tool-group.aui'
import { Image as AssistantImage } from '../../../@/components/assistant-ui/elements/image'
import { ComposerBar, ComposerContext } from '../../../@/components/assistant-ui/elements/composer'
import { ConversationMapAui } from '../../../@/components/assistant-ui/elements/conversation-map.aui'
import { ApprovalCard } from '../../../@/components/assistant-ui/elements/approval-card'
import { ElicitationForm, type ElicitationField } from '../../../@/components/assistant-ui/elements/elicitation-form'
import {
  ModelSelectorContent, ModelSelectorEffortButton, ModelSelectorList, ModelSelectorRoot, ModelSelectorSearch,
  ModelSelectorTrigger, ModelSelectorValue,
} from '../../../@/components/assistant-ui/elements/model-selector'
import type { Session } from '@/types/studio'
import '@/App.css'
import 'katex/dist/katex.min.css'

const StreamdownTextPrimitive = lazy(async () => {
  const [
    { StreamdownTextPrimitive, normalizeMathDelimiters },
    { code }, { math }, { mermaid },
  ] = await Promise.all([
    import('@assistant-ui/react-streamdown'),
    import('@streamdown/code'),
    import('@streamdown/math'),
    import('@streamdown/mermaid'),
  ])
  return {
    default: function ScientificMarkdown({ caret }: { caret?: 'block' | 'circle' }) {
      return <StreamdownTextPrimitive plugins={{ code, math, mermaid }} shikiTheme={['github-light', 'github-dark']} preprocess={normalizeMathDelimiters} caret={caret} />
    },
  }
})
function configChoices(option: SessionConfigOption) {
  return option.options.flatMap((choice) => 'group' in choice ? choice.options : [choice])
}
type NativeSubagent = {
  id: string; title?: string; description?: string; state?: SessionEventPayload['state']
  capabilities?: SessionEventPayload['capabilities']; cwd?: string | null
}
function AgentToolCall(part: { toolName: string; argsText: string; args: unknown; result?: unknown; artifact?: unknown; isError?: boolean; status: { type: string } }) {
  const result = part.result && typeof part.result === 'object' ? part.result as { acpStatus?: string; value?: unknown } : undefined
  const output = result?.value ?? part.result ?? part.artifact
  const outputImage = findImageSource(output)
  const args = part.args && typeof part.args === 'object' ? part.args as Record<string, unknown> : {}
  const command = args.command ?? args.cmd
  const path = args.path ?? args.file_path ?? args.filePath
  const preview = [command, path, args.query, args.pattern, args.url].find((value) => typeof value === 'string')
  const status = result?.acpStatus ?? (part.isError ? 'failed' : part.status.type)
  const normalized = String(status).toLowerCase()
  const Icon = typeof command === 'string' ? TerminalSquare : typeof path === 'string' ? FileText : /job|submit|scientific/i.test(part.toolName) ? FlaskConical : /mcp__/i.test(part.toolName) ? Network : Wrench
  return <details className="assistant-tool-call">
    <summary>
      <span className="assistant-tool-call-icon"><Icon size={14} /></span>
      <span className="assistant-tool-call-name">{typeof command === 'string' ? 'Run command' : typeof path === 'string' ? /read|list|get/i.test(part.toolName) ? 'Read file' : 'Update file' : part.toolName.replaceAll('_', ' ')}</span>
      {typeof preview === 'string' && <span className="assistant-tool-call-preview">{preview}</span>}
      <span className={`assistant-tool-call-status ${normalized.includes('fail') || part.isError ? 'failed' : normalized.includes('complete') || normalized === 'complete' ? 'complete' : 'running'}`} aria-label={normalized.includes('fail') || part.isError ? 'Failed' : normalized.includes('complete') || normalized === 'complete' ? 'Completed' : 'Running'}>{normalized.includes('fail') || part.isError ? <X size={13} /> : normalized.includes('complete') || normalized === 'complete' ? <CircleCheck size={13} /> : <LoaderCircle size={13} className="spin" />}</span>
      <ChevronDown className="assistant-tool-call-chevron" size={14} />
    </summary>
    <div className="assistant-tool-call-content">
      <strong>Input</strong><pre>{part.argsText || JSON.stringify(part.args, null, 2)}</pre>
      {outputImage
        ? <><strong>Result</strong><AssistantImage type="image" image={outputImage} status={{ type: 'complete' }} /></>
        : output != null && <><strong>Result</strong><pre>{typeof output === 'string' ? output : JSON.stringify(output, null, 2)}</pre></>}
    </div>
  </details>
}

function findImageSource(value: unknown, depth = 0): string | undefined {
  if (depth > 5 || !value) return undefined
  if (typeof value === 'string') {
    if (/^(data:image\/|https?:\/\/)/i.test(value)) return value
    const mimeType = value.startsWith('iVBORw0KGgo') ? 'image/png'
      : value.startsWith('/9j/') ? 'image/jpeg'
        : value.startsWith('R0lGOD') ? 'image/gif'
          : value.startsWith('UklGR') ? 'image/webp'
            : undefined
    if (mimeType) return `data:${mimeType};base64,${value}`
  }
  if (Array.isArray(value)) {
    return value.map((item) => findImageSource(item, depth + 1)).find(Boolean)
  }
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
const MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
class PdfAttachmentAdapter implements AttachmentAdapter {
  accept = 'application/pdf'

  async add({ file }: { file: File }): Promise<PendingAttachment> {
    return { id: crypto.randomUUID(), type: 'document', name: file.name, contentType: file.type || this.accept, file, status: { type: 'requires-action', reason: 'composer-send' } }
  }

  async send(attachment: PendingAttachment, options?: { signal?: AbortSignal }): Promise<CompleteAttachment> {
    if (options?.signal?.aborted) throw options.signal.reason
    const bytes = new Uint8Array(await attachment.file.arrayBuffer())
    let binary = ''
    for (let offset = 0; offset < bytes.length; offset += 0x8000) binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
    return { ...attachment, status: { type: 'complete' }, content: [{ type: 'file', filename: attachment.name, data: btoa(binary), mimeType: this.accept }] }
  }

  async remove(): Promise<void> {}
}
function createStudioAttachmentAdapter() {
  const imageAdapter = new SimpleImageAttachmentAdapter()
  imageAdapter.accept = 'image/jpeg,image/png,image/gif,image/webp'
  const adapters = [imageAdapter, new SimpleTextAttachmentAdapter(), new PdfAttachmentAdapter()]
  const limitedAdapters = adapters.map((adapter): AttachmentAdapter => ({
    accept: adapter.accept,
    add({ file }) {
      if (file.size > MAX_ATTACHMENT_BYTES) throw new Error('Attachments must be 5 MB or smaller')
      return adapter.add({ file })
    },
    send: (attachment, options) => adapter.send(attachment, options),
    remove: () => adapter.remove(),
  }))
  return new CompositeAttachmentAdapter(limitedAdapters)
}
function toPromptAttachments(attachments: readonly CompleteAttachment[]): PromptAttachment[] {
  return attachments.map((attachment) => ({
    id: attachment.id,
    name: attachment.name,
    type: attachment.type as PromptAttachment['type'],
    content_type: attachment.contentType,
    content: (attachment.content ?? []).flatMap((part): PromptAttachment['content'] => {
      if (part.type === 'text') return [{ type: 'text', text: part.text }]
      if (part.type === 'image') {
        const match = /^data:([^;,]+);base64,(.+)$/.exec(part.image)
        if (!match) throw new Error(`Could not read image attachment ${attachment.name}`)
        return [{ type: 'image', mime_type: match[1], data: match[2] }]
      }
      if (part.type === 'file' && part.mimeType === 'application/pdf') return [{ type: 'file', mime_type: part.mimeType, data: part.data }]
      throw new Error(`Unsupported attachment: ${attachment.name}`)
    }),
  }))
}
function fromPromptAttachments(attachments: PromptAttachment[] = []) {
  return attachments.map((attachment) => ({
    id: attachment.id, name: attachment.name, type: attachment.type, contentType: attachment.content_type,
    status: { type: 'complete' as const },
    content: attachment.content.map((part) => part.type === 'text'
      ? part
      : part.type === 'image'
        ? { type: 'image' as const, image: `data:${part.mime_type};base64,${part.data}`, filename: attachment.name }
        : { type: 'file' as const, data: part.data, mimeType: part.mime_type, filename: attachment.name }),
  }))
}
function nativeSessionIsActive(state?: string | null) {
  return ['queued', 'starting', 'active', 'running', 'working'].includes((state ?? 'working').toLowerCase())
}
function contentText(content: SessionEventPayload['content']): string {
  if (typeof content === 'string') return content
  if (Array.isArray(content)) return content.map((part) => part.text ?? contentText(part.content)).join('')
  return content?.text ?? ''
}
function planText(payload: SessionEventPayload) {
  const entries = payload.entries?.flatMap(({ content, status }) => content
    ? [`- **${status ?? 'pending'}** ${content}`]
    : []) ?? []
  return entries.length ? `**Plan**\n\n${entries.join('\n')}` : ''
}

type ChatMessage = ThreadMessageLike & { id: string; createdAt: Date }
type ACPToolPart = { type: 'tool-call'; toolCallId: string; toolName: string; args: ToolCallMessagePart['args']; argsText: string; result?: unknown; isError?: boolean; isPreliminary?: boolean }
type ACPMessagePart = { type: 'text'; text: string; plan?: boolean } | { type: 'image'; id?: string; image: string; filename?: string } | ACPToolPart

function appendACPContent(parts: ACPMessagePart[], content: SessionEventPayload['content']) {
  const blocks = Array.isArray(content) ? content : [content]
  for (const block of blocks) {
    if (typeof block === 'string') {
      appendTextPart(parts, block)
      continue
    }
    if (!block || typeof block !== 'object') continue
    const mimeType = block.mimeType ?? block.mime_type
    const resource = block.type === 'resource' ? block.resource : undefined
    const image = block.type === 'image'
      ? typeof block.data === 'string' && mimeType?.startsWith('image/')
        ? `data:${mimeType};base64,${block.data}`
        : block.uri
      : resource?.mimeType?.startsWith('image/') && resource.blob
        ? `data:${resource.mimeType};base64,${resource.blob}`
        : undefined
    if (image) {
      parts.push({ type: 'image', image })
      continue
    }
    const text = typeof block.text === 'string' ? block.text : contentText(block.content)
    appendTextPart(parts, text)
  }
}

function appendTextPart(parts: ACPMessagePart[], text: string) {
  if (!text) return
  const last = parts.at(-1)
  if (last?.type === 'text' && !last.plan) last.text += text
  else parts.push({ type: 'text', text })
}

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })
const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: 'short' })
const markdownTextPattern = /\n|```|`|\\\(|\\\[|[*_~]|\[[^\]]+\]\(|^\s{0,3}(?:#{1,6}\s|>|[-+*]\s|\d+\.\s)/m

const ChatTextPart: TextMessagePartComponent = ({ text, status }) => {
  const hasText = Boolean(text.trim())
  return <div className="assistant-markdown">
    {markdownTextPattern.test(text)
      ? hasText && <Suspense fallback={<span className="inline-block min-h-4" />}><StreamdownTextPrimitive caret={status.type === 'running' ? 'block' : undefined} /></Suspense>
      : <StreamingText segments={[{ text }]} count={text.split(' ').length} streaming={status.type === 'running' && hasText} className="min-h-0 max-w-none text-inherit" />}
  </div>
}

function ChatMessageRow({ message, onRetry }: { message: ChatMessage; onRetry?: () => Promise<void> }) {
  const previousCreatedAt = useAuiState((state) =>
    state.message.index > 0 ? state.thread.messages[state.message.index - 1]?.createdAt : undefined,
  )
  const day = dateFormat.format(message.createdAt)
  const newDay = !previousCreatedAt || dateFormat.format(previousCreatedAt) !== day
  const waiting = message.role === 'assistant' && message.status?.type === 'running' && message.content.length === 0
  const failed = message.role === 'assistant' && message.status?.type === 'incomplete' && message.status.reason === 'error'
  const detail = failed && typeof message.status.error === 'string' ? message.status.error : 'The agent could not complete this response.'

  return <>
    {newDay && <div role="separator" className="my-2 flex items-center gap-3 px-2 text-xs text-muted-foreground"><span className="h-px flex-1 bg-border" />{day}<span className="h-px flex-1 bg-border" /></div>}
    <MessagePrimitive.Root id={`message-${encodeURIComponent(message.id)}`} className={cn('group relative max-w-full px-2 text-sm leading-relaxed', message.role === 'user' && 'ml-auto max-w-[85%] rounded-2xl bg-muted px-4 py-3')}>
      <MessagePrimitive.Parts components={{ Text: ChatTextPart, Image: AssistantImage, ToolGroup, tools: { Fallback: AgentToolCall } }} />
      {waiting && <TypingIndicator variant="bare" className="px-1 py-2" />}
      {failed && <MessageFailure detail={detail} onRetry={onRetry} />}
      {message.role === 'assistant' && message.status?.type !== 'running' && <ActionBarPrimitive.Root hideWhenRunning autohide="never" className="mt-1 flex items-center gap-1 text-muted-foreground">
        <ActionBarPrimitive.Copy aria-label="Copy response" title="Copy response" className="inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-xs hover:bg-accent"><Copy size={13} /></ActionBarPrimitive.Copy>
        <ActionBarMorePrimitive.Root>
          <ActionBarMorePrimitive.Trigger aria-label="More message actions" title="More" className="inline-flex size-7 items-center justify-center rounded-md hover:bg-accent"><MoreHorizontal size={15} /></ActionBarMorePrimitive.Trigger>
          <ActionBarMorePrimitive.Content align="start" side="bottom" sideOffset={4} className="z-50 min-w-40 rounded-lg border bg-popover p-1 text-popover-foreground shadow-md">
            <ActionBarPrimitive.ExportMarkdown asChild>
              <ActionBarMorePrimitive.Item className="flex cursor-default items-center gap-2 rounded-md px-2 py-1.5 text-xs outline-none focus:bg-accent"><FileText size={13} />Export as Markdown</ActionBarMorePrimitive.Item>
            </ActionBarPrimitive.ExportMarkdown>
          </ActionBarMorePrimitive.Content>
        </ActionBarMorePrimitive.Root>
      </ActionBarPrimitive.Root>}
      {message.role === 'user' && <MessagePrimitive.Attachments>{({ attachment }) => <AttachmentPrimitive.Root className="mt-2 inline-flex items-center gap-2 rounded-lg border bg-background px-2 py-1.5 text-xs"><Paperclip size={13} /><AttachmentPrimitive.Name />{attachment.content?.some((part) => part.type === 'image') && <img className="ml-1 size-10 rounded object-cover" src={(attachment.content?.find((part) => part.type === 'image') as { image: string }).image} alt={attachment.name} />}</AttachmentPrimitive.Root>}</MessagePrimitive.Attachments>}
      {message.role === 'assistant' && message.status?.type !== 'running' && <time dateTime={message.createdAt.toISOString()} title={message.createdAt.toLocaleString()} className="mt-2 block text-[10px] text-muted-foreground/70">{timeFormat.format(message.createdAt)}</time>}
    </MessagePrimitive.Root>
  </>
}

function MessageFailure({ detail, onRetry }: { detail: string; onRetry?: () => Promise<void> }) {
  const [retrying, setRetrying] = useState(false)

  if (!onRetry) return <p role="alert" className="mt-2 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">{detail}</p>

  return <ErrorState
    title="Response failed"
    detail={detail}
    retrying={retrying}
    onRetry={() => {
      if (!onRetry) return
      setRetrying(true)
      void onRetry().catch(() => setRetrying(false))
    }}
    className="max-w-none"
  />
}

function NativePlan({ entries }: { entries: NonNullable<SessionEventPayload['entries']> }) {
  const steps = entries.filter((entry) => entry.content).map((entry) => ({ label: entry.content!, id: entry.content }))
  const active = entries.filter((entry) => entry.content).findIndex((entry) => !['completed', 'done'].includes((entry.status ?? '').toLowerCase()))
  return <AgentPlan steps={steps} activeIndex={active < 0 ? steps.length : active} className="mt-2 max-w-none" />
}

function ElicitationCard({ event, base, onError, response }: {
  event: SessionEvent
  base: string
  onError: (message: string) => void
  response?: { action?: SessionEventPayload['action']; content?: SessionEventPayload['content'] }
}) {
  const schema = event.payload.mode?.requestedSchema
  const properties = Object.entries(schema?.properties ?? {})
  const responseContent = response?.content && typeof response.content === 'object' && !Array.isArray(response.content)
    ? response.content as Record<string, unknown>
    : undefined
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(
    properties.map(([name, field]) => [name, field.default == null ? '' : String(field.default)]),
  ))
  const [state, setState] = useState<'request' | 'accepted' | 'declined'>('request')
  const [pending, setPending] = useState(false)
  // shortcut: supports flat scalar fields and string choices; add nested and multi-value fields when ACP requests them.
  const fields: ElicitationField[] = properties.map(([name, field]) => ({
    name,
    label: field.title || name,
    value: String(responseContent?.[name] ?? values[name] ?? (field.default == null ? '' : field.default)),
    kind: field.enum?.length ? 'choice' : field.type === 'boolean' ? 'toggle' : 'text',
    options: field.enum?.map(String),
    required: schema?.required?.includes(name),
  }))

  async function respond(action: 'accept' | 'decline') {
    setPending(true)
    try {
      const content = Object.fromEntries(properties.flatMap(([name, field]) => {
        const value = values[name] ?? (field.default == null ? '' : String(field.default))
        if (value === '') return []
        const result = field.type === 'boolean' ? value === 'true'
          : field.type === 'integer' ? Number.parseInt(value, 10)
            : field.type === 'number' ? Number(value)
              : field.enum?.find((choice) => String(choice) === value) ?? value
        return [[name, result]]
      }))
      await api(`${base}/elicitation/${event.payload.elicitation_id}`, {
        method: 'POST',
        body: JSON.stringify({
          action,
          request_id: event.payload.request_id,
          content: action === 'accept' ? content : undefined,
        }),
      })
      setState(action === 'accept' ? 'accepted' : 'declined')
    } catch (problem) {
      onError(problem instanceof Error ? problem.message : 'Could not submit your response')
    } finally {
      setPending(false)
    }
  }
  return <ElicitationForm
    server="Agent"
    message={event.payload.message || 'The agent needs your input to continue.'}
    fields={fields}
    state={response ? response.action === 'accept' ? 'accepted' : 'declined' : state}
    onFieldChange={response ? undefined : (name, value) => setValues((current) => ({ ...current, [name]: value }))}
    onAccept={response ? undefined : () => void respond('accept')}
    onDecline={response ? undefined : () => void respond('decline')}
    aria-label="Agent question"
    className={pending ? 'pointer-events-none opacity-60' : undefined}
  />
}

export function SessionChat({ projectId, session, onRetry }: { projectId: string; session: Session; chatId?: string; onRetry?: () => Promise<void> }) {
  const nativeInspectorTarget = useContext(SessionInspectorContext)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [events, setEvents] = useState<SessionEvent[]>([])
  const [storedMessages, setStoredMessages] = useState<StoredChatMessage[]>([])
  const [optimistic, setOptimistic] = useState<ChatMessage[]>([])
  const [isRunning, setIsRunning] = useState(() => session.is_generating ?? false)
  const [error, setError] = useState('')
  const [configOptions, setConfigOptions] = useState<SessionConfigOption[]>([])
  const [configPending, setConfigPending] = useState(false)
  const [selectedNativeId, setSelectedNativeId] = useState<string | null>(null)
  const [timelineOpen, setTimelineOpen] = useState(false)
  const [stoppingNativeIds, setStoppingNativeIds] = useState<Set<string>>(() => new Set())
  const [permissionDecisions, setPermissionDecisions] = useState<Record<string, string>>({})
  const [pendingPermissionDecisions, setPendingPermissionDecisions] = useState<Set<string>>(() => new Set())
  const [observedNativeSessionId, setNativeSessionId] = useState(session.native_session_id)
  const nativeSessionId = session.native_session_id ?? observedNativeSessionId
  const attachmentAdapter = useMemo(() => createStudioAttachmentAdapter(), [])
  const lastEventId = useRef(0)
  const initialGenerating = useRef(session.is_generating)
  const pendingPromptIds = useRef(new Set<string>())
  const [replyStartedAt, setReplyStartedAt] = useState<Map<string, Date>>(() => new Map())
  const base = `/api/v1/projects/${projectId}/sessions/${session.id}`

  useEffect(() => {
    let active = true
    let polling = false
    let stream: EventSource | undefined
    const poll = async () => {
      if (!active || polling) return
      polling = true
      try {
        const messages = await api<StoredChatMessage[]>(`${base}/messages`)
        if (!active) return
        setStoredMessages(messages)
      } catch (problem) { if (active) setError(problem instanceof Error ? problem.message : 'Could not load chat messages') }
      finally { polling = false }
    }
    const connect = (after: number) => {
      stream = new EventSource(`${base}/events/stream?after=${after}`, { withCredentials: true })
      stream.onmessage = (message) => {
        const id = Number(message.lastEventId)
        if (!id || id <= lastEventId.current) return
        const event = { id, ...JSON.parse(message.data) } as SessionEvent
        lastEventId.current = id
        if (event.payload.client_id && event.kind !== 'prompt') {
          setReplyStartedAt((current) => current.has(event.payload.client_id!) ? current : new Map(current).set(event.payload.client_id!, new Date()))
        }
        setEvents((current) => appendSessionEvent(current, event))
        if (event.kind === 'prompt' && event.payload.client_id) {
          pendingPromptIds.current.add(event.payload.client_id)
          setIsRunning(true)
          void queryClient.invalidateQueries({ queryKey: projectKeys.sessions(projectId) })
        }
        if (event.kind === 'session_config_options' && Array.isArray(event.payload.options)) {
          setConfigOptions(event.payload.options as SessionConfigOption[])
          if (event.payload.acp_session_id) setNativeSessionId(event.payload.acp_session_id)
        }
        if (event.kind === 'config_option_error') {
          if (event.payload.message === 'This ACP agent does not support session options') {
            setConfigOptions([])
            setError('')
            return
          }
          if (Array.isArray(event.payload.options)) setConfigOptions(event.payload.options as SessionConfigOption[])
          setError(typeof event.payload.message === 'string' ? event.payload.message : 'Could not update agent settings')
        }
        if (event.kind === 'error' && !event.payload.client_id) {
          setError(typeof event.payload.message === 'string' ? event.payload.message : 'The agent could not complete this response')
        }
        if (['prompt_complete', 'error'].includes(event.kind) && event.payload.client_id) {
          pendingPromptIds.current.delete(event.payload.client_id)
          setIsRunning(pendingPromptIds.current.size > 0)
          void queryClient.invalidateQueries({ queryKey: projectKeys.sessions(projectId) })
        }
      }
    }

    const loadHistory = async () => {
      const history: SessionEvent[] = []
      let cursor = 0
      while (active) {
        const batch = await api<SessionEvent[]>(`${base}/events?after=${cursor}`)
        history.push(...batch)
        if (batch.length < 500) break
        cursor = batch[batch.length - 1].id
      }
      if (!active) return
      const replayed = replaySessionEvents(history, initialGenerating.current)
      lastEventId.current = replayed.cursor
      setReplyStartedAt(replayed.promptStartedAt)
      pendingPromptIds.current = replayed.isGenerating ? replayed.pendingPromptIds : new Set()
      setEvents(replayed.events)
      setIsRunning(replayed.isGenerating)
      const configEvent = [...history].reverse().find((event) => event.kind === 'session_config_options')
      if (configEvent && Array.isArray(configEvent.payload.options)) {
        setConfigOptions(configEvent.payload.options as SessionConfigOption[])
        if (configEvent.payload.acp_session_id) setNativeSessionId(configEvent.payload.acp_session_id)
      }
      connect(lastEventId.current)
    }
    void poll()
    void loadHistory().catch((problem) => {
      if (active) setError(problem instanceof Error ? problem.message : 'Could not load session events')
    })
    const timer = window.setInterval(() => { void poll() }, 1000)
    return () => { active = false; stream?.close(); window.clearInterval(timer) }
  }, [base, projectId, queryClient])

  const onNew = useCallback(async (message: AppendMessage) => {
    const text = message.content.flatMap((part) => part.type === 'text' ? [part.text] : []).join('\n').trim()
    const attachments = message.attachments ?? []
    if (!text && !attachments.length) return
    const promptAttachments = toPromptAttachments(attachments)
    const clientId = crypto.randomUUID()
    setError('')
    pendingPromptIds.current.add(clientId)
    setIsRunning(true)
    setOptimistic((current) => [...current, { id: clientId, role: 'user', content: text, attachments, createdAt: new Date() }])
    try {
      const saved = await api<{ id: string }>(`${base}/prompt`, { method: 'POST', body: JSON.stringify({ text, attachments: promptAttachments, client_id: clientId }) })
      setOptimistic((current) => current.map((item) => item.id === clientId ? { ...item, id: saved.id } : item))
    } catch (problem) {
      pendingPromptIds.current.delete(clientId)
      setIsRunning(pendingPromptIds.current.size > 0)
      setError(problem instanceof Error ? problem.message : 'Could not send prompt')
    }
  }, [base])

  const changeConfigOption = useCallback(async (configId: string, value: string) => {
    setConfigOptions((options) => options.map((option) => option.id === configId ? { ...option, currentValue: value } : option))
    setConfigPending(true)
    try {
      await api(`${base}/config-option`, { method: 'POST', body: JSON.stringify({ config_id: configId, value }) })
      setError('')
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Could not update agent settings')
    } finally {
      setConfigPending(false)
    }
  }, [base])

  const modelOption = configOptions.find((option) => option.type !== 'boolean' && (option.category === 'model' || (/model/i.test(option.id) && !/effort|reasoning|thought/i.test(option.id))))
  const effortOption = configOptions.find((option) => option.type !== 'boolean' && (option.category === 'thought_level' || /effort|reasoning|thought/i.test(option.id)))
  const contextUsage = useMemo(() => {
    if (!nativeSessionId) return undefined
    const update = [...events].reverse().find(({ kind, payload }) =>
      kind === 'usage_update' && payload.acp_session_id === nativeSessionId &&
      Number.isFinite(payload.used) && Number.isFinite(payload.size) &&
      (payload.used ?? -1) >= 0 && (payload.size ?? 0) > 0,
    )?.payload
    return update ? { used: Math.round(update.used! / 1000), total: Math.round(update.size! / 1000) } : undefined
  }, [events, nativeSessionId])
  const sessionModels = modelOption ? configChoices(modelOption).map(({ value, name: label }) => {
    const [, ...modelParts] = label.split(' / ')
    const name = modelParts.length ? modelParts.join(' / ') : label
    return { id: value, name, icon: modelIcon(value, name) }
  }) : []

  const onCancel = useCallback(async () => {
    const clientId = [...pendingPromptIds.current].at(-1)
    if (!clientId) return
    try { await api(`${base}/prompt/cancel`, { method: 'POST', body: JSON.stringify({ client_id: clientId }) }) }
    catch (problem) { setError(problem instanceof Error ? problem.message : 'Could not stop generation') }
  }, [base])

  const acpReplies = useMemo(() => {
    const replies = new Map<string, { parts: ACPMessagePart[]; tools: Map<string, number>; planIndex?: number; done: boolean; failed: boolean; error?: string }>()
    for (const event of events) {
      const payload = event.payload
      if (!payload.client_id || (payload.acp_session_id && payload.acp_session_id !== nativeSessionId)) continue
      const reply = replies.get(payload.client_id) ?? { parts: [], tools: new Map<string, number>(), done: false, failed: false }
      replies.set(payload.client_id, reply)
      if (event.kind === 'prompt_complete' || event.kind === 'error') {
        reply.done = true
        reply.failed = event.kind === 'error'
        if (reply.failed) reply.error = payload.message ?? 'The agent could not complete this response'
        continue
      }
      if (event.kind === 'agent_message_chunk') {
        appendACPContent(reply.parts, payload.content)
        continue
      }
      if (event.kind === 'plan' || event.kind === 'plan_update') {
        const text = planText(payload)
        if (text) {
          const part = { type: 'text' as const, text, plan: true }
          if (reply.planIndex === undefined) {
            reply.planIndex = reply.parts.length
            reply.parts.push(part)
          } else reply.parts[reply.planIndex] = part
        }
        continue
      }
      if (!['tool_call', 'tool_call_update'].includes(event.kind)) continue
      const tool = (payload.toolCall ?? payload) as Record<string, unknown>
      const id = String(tool.toolCallId ?? payload.toolCallId ?? event.id)
      const index = reply.tools.get(id)
      const previous = index === undefined ? {} : reply.parts[index] as Record<string, unknown>
      const input = tool.rawInput ?? previous.args ?? {}
      const status = String(tool.status ?? (previous.result as { acpStatus?: string } | undefined)?.acpStatus ?? 'running')
      const output = tool.rawOutput ?? tool.content ?? (previous.result as { value?: unknown } | undefined)?.value ?? previous.artifact
      const call = {
        type: 'tool-call' as const, toolCallId: id,
        toolName: String(tool.title ?? tool.name ?? previous.toolName ?? 'Tool call'),
        argsText: typeof input === 'string' ? input : JSON.stringify(input, null, 2),
        args: typeof input === 'object' && input !== null ? input as ACPToolPart['args'] : {},
        ...(['completed', 'failed'].includes(status)
          ? { result: { acpStatus: status, value: output } }
          : output == null ? {} : { artifact: output }),
        isError: status === 'failed',
        isPreliminary: !['completed', 'failed'].includes(status),
      } as ACPToolPart
      if (index === undefined) { reply.tools.set(id, reply.parts.length); reply.parts.push(call) }
      else reply.parts[index] = call
      const image = findImageSource(output)
      if (image) {
        const imageId = `tool-image-${id}`
        const imageIndex = reply.parts.findIndex((part) => part.type === 'image' && part.id === imageId)
        const duplicateImageIndex = reply.parts.findIndex((part) => part.type === 'image' && part.image === image)
        const imagePart: ACPMessagePart = { type: 'image', id: imageId, image }
        if (imageIndex !== -1) reply.parts[imageIndex] = imagePart
        else if (duplicateImageIndex === -1) reply.parts.push(imagePart)
      }
    }
    return replies
  }, [events, nativeSessionId])
  const messages = useMemo(() => {
    const clientByUserMessage = new Map(events
      .filter((event) => event.kind === 'prompt' && event.payload.client_id && event.payload.message_id)
      .map((event) => [event.payload.message_id!, event.payload.client_id!]))
    const createdAtByClientId = new Map<string, Date>()
    for (const message of storedMessages) {
      const clientId = message.role === 'user' ? clientByUserMessage.get(message.id) : undefined
      if (clientId) createdAtByClientId.set(clientId, new Date(message.created_at))
    }
    for (const message of optimistic) createdAtByClientId.set(message.id, message.createdAt)
    const renderedReplies = new Set<string>()
    const attachmentsByMessageId = new Map(events
      .filter((event) => event.kind === 'prompt' && event.payload.message_id)
      .map((event) => [event.payload.message_id!, fromPromptAttachments(event.payload.attachments)]))
    const persisted = storedMessages.map((message, index) => {
      if (message.role === 'user') {
        return { id: message.id, role: message.role, content: message.content, attachments: attachmentsByMessageId.get(message.id) ?? [], createdAt: new Date(message.created_at) }
      }
      const previousUserMessage = storedMessages.slice(0, index).findLast((item) => item.role === 'user')
      const clientId = message.client_id ?? (previousUserMessage
        ? clientByUserMessage.get(previousUserMessage.id) : undefined)
      const reply = clientId ? acpReplies.get(clientId) : undefined
      if (!reply) return { id: message.id, role: message.role, content: message.content, createdAt: new Date(message.created_at) }
      renderedReplies.add(clientId!)
      // Assistant messages reach storage only after their prompt completes.
      // The terminal event may be missing on resume, so persisted replies are
      // settled even when the reconstructed event stream has no completion.
      const status = reply.failed
        ? { type: 'incomplete' as const, reason: 'error' as const, error: reply.error }
        : { type: 'complete' as const, reason: 'stop' as const }
      if (!reply.parts.length) return { id: message.id, role: message.role, content: message.content, status, createdAt: new Date(message.created_at) }
      const parts = [...reply.parts]
      const streamedText = parts.flatMap((part) => part.type === 'text' && !part.plan ? [part.text] : []).join('')
      if (streamedText !== message.content) {
        let textAdded = false
        const rest = parts.flatMap((part): ACPMessagePart[] => {
          if (part.type !== 'text' || part.plan) return [part]
          if (textAdded) return []
          textAdded = true
          return [{ type: 'text', text: message.content }]
        })
        if (!textAdded) rest.unshift({ type: 'text', text: message.content })
        return { id: message.id, role: message.role, content: rest, status, createdAt: new Date(message.created_at) }
      }
      return { id: message.id, role: message.role, content: parts, status, createdAt: new Date(message.created_at) }
    })
    const storedIds = new Set(storedMessages.map((message) => message.id))
    const pending = [...acpReplies].filter(([id, reply]) => !renderedReplies.has(id) && isRunning && !reply.done).flatMap(([id, reply]) => {
      const content = reply.parts.filter((part) => part.type !== 'text' || part.plan || !storedMessages.some(
        (message) => message.role === 'assistant' && message.content.includes(part.text),
      ))
      return content.length || !reply.done || reply.failed ? [{
        id: `stream-${id}`,
        role: 'assistant' as const,
        content,
        status: reply.done
          ? reply.failed ? { type: 'incomplete' as const, reason: 'error' as const, error: reply.error } : { type: 'complete' as const, reason: 'stop' as const }
          : isRunning ? { type: 'running' as const } : { type: 'complete' as const, reason: 'stop' as const },
        createdAt: replyStartedAt.get(id) ?? createdAtByClientId.get(id) ?? new Date(),
      }] : []
    })
    return [...persisted, ...optimistic.filter((message) => !storedIds.has(message.id)), ...pending]
  }, [acpReplies, events, isRunning, optimistic, replyStartedAt, storedMessages])
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({ messages, isRunning, convertMessage: (message) => message, onNew, onCancel, isSendDisabled: configPending, adapters: { attachments: attachmentAdapter } })
  const permissionRequests = events.filter(isPermissionRequest)
  const elicitationRequests = events.filter(isElicitationRequest)
  const nativeSubagents = useMemo(() => {
    const sessions = new Map<string, NativeSubagent>()
    for (const event of events) {
      const payload = event.payload
      if (event.kind !== 'subagent_update' || payload.acp_session_id !== nativeSessionId || !payload.sessionId) continue
      const previous = sessions.get(payload.sessionId) ?? { id: payload.sessionId }
      sessions.set(payload.sessionId, {
        ...previous,
        title: payload.title ?? previous.title,
        description: payload.description ?? previous.description,
        state: 'state' in payload ? payload.state : previous.state,
        capabilities: 'capabilities' in payload ? payload.capabilities : previous.capabilities,
        cwd: 'cwd' in payload ? payload.cwd : previous.cwd,
      })
    }
    return [...sessions.values()]
  }, [events, nativeSessionId])
  const selectedNative = nativeSubagents.find((child) => child.id === selectedNativeId)
  const nativeActivity = useMemo(() => {
    if (!selectedNative) return []
    const rows: { id: string; kind: string; text: string; payload: SessionEventPayload }[] = []
    const chunks = new Map<string, number>()
    const toolCalls = new Map<string, number>()
    let planIndex: number | undefined
    for (const event of events) {
      if (event.payload.acp_session_id !== selectedNative.id) continue
      if (['agent_message', 'agent_message_chunk', 'session_message', 'session_message_chunk'].includes(event.kind)) {
        const role = event.kind.startsWith('session_message') ? 'Agent message' : 'Agent'
        const id = `${role}:${event.payload.messageId ?? event.id}`
        const text = contentText(event.payload.content) || event.payload.message || event.payload.text || ''
        const index = chunks.get(id)
        if (index === undefined) {
          chunks.set(id, rows.length)
          rows.push({ id, kind: role, text, payload: event.payload })
        } else if (event.kind.endsWith('_chunk')) rows[index].text += text
        else rows[index].text = text
      } else if (['tool_call', 'tool_call_update'].includes(event.kind)) {
        const id = event.payload.toolCallId ?? String(event.id)
        const index = toolCalls.get(id)
        if (index === undefined) {
          toolCalls.set(id, rows.length)
          rows.push({ id, kind: 'Tool call', text: event.payload.title ?? '', payload: event.payload })
        } else {
          rows[index] = {
            ...rows[index],
            text: event.payload.title ?? rows[index].text,
            payload: { ...rows[index].payload, ...event.payload },
          }
        }
      } else if (event.kind === 'plan' || event.kind === 'plan_update') {
        const text = planText(event.payload)
        if (text) {
          const row = { id: 'plan', kind: 'Plan', text, payload: event.payload }
          if (planIndex === undefined) {
            planIndex = rows.length
            rows.push(row)
          } else rows[planIndex] = row
        }
      } else if (event.kind === 'terminal_update') {
        rows.push({ id: String(event.id), kind: event.kind.replaceAll('_', ' '), text: event.payload.title ?? '', payload: event.payload })
      }
    }
    return rows
  }, [events, selectedNative])
  const timelineSteps = useMemo(() => nativeActivity.map((item) => ({
    id: item.id,
    verb: item.kind,
    chip: (item.text || 'Activity').replace(/\s+/g, ' ').slice(0, 32),
    icon: Activity,
  })), [nativeActivity])

  async function stopNativeSubagent(child: NativeSubagent) {
    setStoppingNativeIds((current) => new Set(current).add(child.id))
    try {
      await api(`${base}/subagents/${encodeURIComponent(child.id)}/cancel`, { method: 'POST' })
    } catch (problem) {
      setStoppingNativeIds((current) => { const next = new Set(current); next.delete(child.id); return next })
      setError(problem instanceof Error ? problem.message : 'Could not stop subagent')
    }
  }

  function nativeSubagentStatus(child: NativeSubagent) {
    return stoppingNativeIds.has(child.id) && nativeSessionIsActive(child.state?.state)
      ? 'cancel_requested'
      : child.state?.state ?? 'working'
  }

  async function decide(id: string, optionId: string) {
    setPendingPermissionDecisions((current) => new Set(current).add(id))
    try {
      await api(`${base}/permissions/${id}`, { method: 'POST', body: JSON.stringify({ option_id: optionId }) })
      setPermissionDecisions((current) => ({ ...current, [id]: optionId }))
    }
    catch (problem) { setError(problem instanceof Error ? problem.message : 'Could not send permission decision') }
    finally {
      setPendingPermissionDecisions((current) => {
        const next = new Set(current)
        next.delete(id)
        return next
      })
    }
  }

  async function cancelPermission(id: string) {
    setPendingPermissionDecisions((current) => new Set(current).add(id))
    try {
      await api(`${base}/permissions/${id}`, { method: 'POST', body: JSON.stringify({ cancel: true }) })
      setPermissionDecisions((current) => ({ ...current, [id]: 'cancelled' }))
    } catch (problem) { setError(problem instanceof Error ? problem.message : 'Could not cancel permission request') }
    finally {
      setPendingPermissionDecisions((current) => { const next = new Set(current); next.delete(id); return next })
    }
  }

  const slashItems: TriggerItem[] = [
    ...(isRunning ? [{ id: 'stop', type: 'command', label: '/stop', description: 'Stop the current response' }] : []),
    { id: 'new', type: 'command', label: '/new', description: 'Start a new research session' },
    ...(session.status === 'interrupted' && onRetry ? [{ id: 'retry', type: 'command', label: '/retry', description: 'Retry the last response' }] : []),
  ]
  const slashAdapter: TriggerAdapter = {
    categories: () => [],
    categoryItems: () => [],
    search: (query) => slashItems.filter((item) => `${item.label} ${item.description ?? ''}`.toLowerCase().includes(query.toLowerCase())),
  }

  const nativeSubagentPanel = nativeSubagents.length > 0 && <aside className="native-subagent-browser" aria-label="Native subagents">
    <header><div><strong>Child agents</strong><span>{nativeSubagents.length} {nativeSubagents.length === 1 ? 'session' : 'sessions'}</span></div></header>
    <div className="native-subagent-list">{nativeSubagents.map((child) => <article className="native-subagent-row" key={child.id}>
      <button className="native-subagent-select" aria-pressed={selectedNativeId === child.id} onClick={() => setSelectedNativeId(child.id)}>
        <span className="native-subagent-name">{child.title || child.description || 'Research subagent'}</span>
        <span className="native-subagent-description">{child.description || 'ACP child session'}</span>
        <SessionStatus status={nativeSubagentStatus(child)} />
      </button>
      {child.capabilities?.cancel && <Button variant="ghost" size="icon" aria-label={`${stoppingNativeIds.has(child.id) ? 'Stopping' : 'Stop'} ${child.title || 'subagent'}`} title={stoppingNativeIds.has(child.id) ? 'Waiting for Studio API confirmation' : 'Stop subagent'} disabled={stoppingNativeIds.has(child.id)} onClick={() => void stopNativeSubagent(child)}><CircleStop size={15} /></Button>}
    </article>)}</div>
    {selectedNative ? <section className="native-subagent-inspector" aria-label="Selected subagent activity">
      <header><div><span>Activity</span><strong>{selectedNative.title || 'Subagent session'}</strong></div><Button variant="ghost" size="icon" aria-label="Close selected subagent" onClick={() => setSelectedNativeId(null)}><X size={15} /></Button></header>
      <div className="native-subagent-meta"><SessionStatus status={nativeSubagentStatus(selectedNative)} />{selectedNative.cwd && <code title={selectedNative.cwd}>{selectedNative.cwd}</code>}</div>
      {timelineSteps.length > 0 && <ToolTimeline steps={timelineSteps} visibleSteps={5} streaming={nativeSessionIsActive(selectedNative.state?.state)} open={timelineOpen} onOpenChange={setTimelineOpen} restingLabel="Activity timeline" activeLabel="Working through activity" stats={[]} className="m-3 max-w-none" />}
      <div className="native-subagent-activity">{nativeActivity.length ? nativeActivity.map((item) => <article key={item.id}><strong>{item.kind}</strong>{item.kind === 'Plan' && item.payload.entries?.length ? <NativePlan entries={item.payload.entries} /> : item.text && (['Agent', 'Agent message', 'Plan'].includes(item.kind) ? <MarkdownContent>{item.text}</MarkdownContent> : <span>{item.text}</span>)}{(!item.text || !['Agent', 'Agent message'].includes(item.kind)) && <details><summary>Event details</summary><pre>{JSON.stringify(item.payload, null, 2)}</pre></details>}</article>) : <p>Waiting for this agent to report activity.</p>}</div>
    </section> : <p className="native-subagent-hint">Select an agent to inspect its activity.</p>}
  </aside>

  return <AssistantRuntimeProvider runtime={runtime}><div className={`assistant-chat-wrap${nativeSubagents.length ? ' has-native-subagents' : ''}`}>
    <div className="assistant-session-main">
    {error && <p className="form-error chat-error" role="alert">{error}</p>}
    <ThreadPrimitive.Root className="aui-root flex h-full min-h-0 flex-col">
      <ThreadPrimitive.Viewport className="relative flex min-h-0 flex-1 flex-col overflow-y-auto scroll-smooth" turnAnchor="top">
        <AuiIf condition={(state) => state.thread.messages.filter((message) => message.role === 'user').length >= 4}>
          <ConversationMapAui className="max-md:hidden" />
        </AuiIf>
        <div className="mx-auto flex w-full max-w-[800px] flex-1 flex-col px-4 pt-4">
          <AuiIf condition={(state) => state.thread.isEmpty}>
            <div className="my-auto flex flex-col px-2 pb-8">
              <p className="text-2xl font-medium tracking-tight">How can I help you today?</p>
              <div className="mt-4 flex flex-col">
                {chatSuggestions.map(({ label, prompt }) => <ThreadPrimitive.Suggestion key={label} className="group flex w-full items-baseline gap-2.5 rounded-md px-2 py-2 text-left text-sm transition-colors hover:bg-foreground/[0.03]" prompt={prompt} send={false}><span className="text-muted-foreground/60 font-mono text-xs group-hover:text-foreground">&gt;</span><span>{label}</span></ThreadPrimitive.Suggestion>)}
              </div>
            </div>
          </AuiIf>
          <div className="mb-14 flex flex-col gap-y-6 empty:hidden">
            <ThreadPrimitive.Messages>
              {({ message }) => <ChatMessageRow message={message as ChatMessage} onRetry={onRetry} />}
            </ThreadPrimitive.Messages>
            {permissionRequests.map((event) => {
              const response = events.find((reply) => reply.kind === 'permission_response' && reply.payload.permission_id === event.payload.permission_id)?.payload
              const selectedOptionId = permissionDecisions[event.payload.permission_id] ?? response?.option_id ?? undefined
              const cancelDecision = selectedOptionId === 'cancelled' || response?.cancel === true
              const options = permissionOptions(event.payload)
              const selectedOption = options.find((option) => option.optionId === selectedOptionId)
              const permissionPending = pendingPermissionDecisions.has(event.payload.permission_id)
              const toolCall = event.payload.tool_call && typeof event.payload.tool_call === 'object'
                ? event.payload.tool_call as Record<string, unknown>
                : {}
              const toolCallId = typeof toolCall.toolCallId === 'string' ? toolCall.toolCallId : undefined
              const toolFinished = toolCallId !== undefined && events.some((update) => {
                if (!['tool_call', 'tool_call_update'].includes(update.kind)) return false
                const call = update.payload.toolCall && typeof update.payload.toolCall === 'object'
                  ? update.payload.toolCall as Record<string, unknown>
                  : update.payload
                return call.toolCallId === toolCallId && call.status === 'completed'
              })
              const input = toolCall.rawInput ?? toolCall.arguments ?? toolCall
              return <ApprovalCard
                key={event.payload.permission_id}
                title={String(toolCall.title ?? toolCall.name ?? 'Agent action')}
                subtitle="Permission required to continue"
                description="Review the requested action before allowing it."
                command={typeof input === 'string' ? input : JSON.stringify(input, null, 2)}
                state={toolFinished ? 'done' : permissionPending || selectedOption?.kind.startsWith('allow') ? 'running' : selectedOption || cancelDecision ? 'denied' : 'request'}
                statusLabel={permissionPending ? 'Sending decision…' : undefined}
                options={selectedOptionId || permissionPending ? undefined : options.map((option) => ({
                  id: option.optionId,
                  name: option.name,
                  kind: option.kind,
                  onSelect: () => void decide(event.payload.permission_id, option.optionId),
                }))}
                onCancel={selectedOptionId || permissionPending ? undefined : () => void cancelPermission(event.payload.permission_id)}
                className="max-w-lg rounded-xl"
              />
            })}
            {elicitationRequests.map((event) => <ElicitationCard key={event.id} event={event} base={base} onError={setError} response={events.find((reply) => reply.kind === 'elicitation_response' && reply.payload.elicitation_id === event.payload.elicitation_id)?.payload} />)}
          </div>
          <ThreadPrimitive.ScrollToBottom className="sticky bottom-24 ml-auto grid size-8 place-items-center rounded-full border bg-background text-muted-foreground shadow-sm disabled:opacity-0" aria-label="Scroll to latest message"><ArrowDown size={15} /></ThreadPrimitive.ScrollToBottom>
          <ThreadPrimitive.ViewportFooter className="sticky bottom-0 mt-auto flex flex-col bg-background pb-4 pt-4 md:pb-6">
            <div className="mx-auto w-full max-w-[800px]">
              <ComposerPrimitive.TriggerPopoverRoot>
              <ComposerPrimitive.Root className="relative flex w-full flex-col">
                <ComposerBar className="flex w-full flex-col gap-2 rounded-2xl border-foreground/10 bg-muted/20 p-3 transition-colors focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/20">
                  <ComposerPrimitive.Attachments>{({ attachment }) => <div className="flex items-center gap-2 rounded-lg border bg-background px-2 py-1.5 text-xs"><Paperclip size={13} /><AttachmentPrimitive.Name /><AttachmentPrimitive.Remove className="ml-auto rounded p-1 hover:bg-muted" aria-label={`Remove ${attachment.name}`}><X size={13} /></AttachmentPrimitive.Remove></div>}</ComposerPrimitive.Attachments>
                  <ComposerPrimitive.Input placeholder="Send a message…" rows={1} className="max-h-48 min-h-10 w-full resize-none bg-transparent px-2.5 py-1 text-base leading-6 outline-none placeholder:text-muted-foreground/60" />
                  <ComposerPrimitive.TriggerPopover char="/" adapter={slashAdapter} className="absolute bottom-full left-2 z-50 mb-2 w-72 overflow-hidden rounded-xl border bg-popover p-1 shadow-lg">
                    <ComposerPrimitive.TriggerPopover.Action removeOnExecute onExecute={(item) => {
                      if (item.id === 'stop') void onCancel()
                      if (item.id === 'new') navigate(`/projects/${encodeURIComponent(projectId)}/chats/new`)
                      if (item.id === 'retry') void onRetry?.()
                    }} />
                    <ComposerPrimitive.TriggerPopoverItems>
                      {(items) => items.map((item, index) => <ComposerPrimitive.TriggerPopoverItem key={item.id} item={item} index={index} className="flex w-full items-start justify-between gap-3 rounded-lg px-2.5 py-2 text-left text-sm text-popover-foreground outline-none data-[highlighted]:bg-accent">
                        <span className="font-medium">{item.label}</span><span className="text-right text-xs text-muted-foreground">{item.description}</span>
                      </ComposerPrimitive.TriggerPopoverItem>)}
                    </ComposerPrimitive.TriggerPopoverItems>
                  </ComposerPrimitive.TriggerPopover>
                  <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                    <div className="flex flex-wrap items-center gap-2">{(modelOption || effortOption) && <div className="flex flex-wrap items-center gap-2">
                      {modelOption && <ModelSelectorRoot
                        models={sessionModels}
                        value={modelOption.currentValue}
                        onValueChange={(value) => void changeConfigOption(modelOption.id, value)}
                      >
                        <ModelSelectorTrigger aria-label="Model and agent" size="sm" disabled={configPending} className="h-8 max-w-full rounded-md border-0 bg-transparent px-2 text-xs">
                          <ModelSelectorValue truncate={false} showEffort={false} />
                        </ModelSelectorTrigger>
                        <ModelSelectorContent searchable className="chat-model-popover" style={{ width: 'min(420px, calc(100vw - 24px))', minWidth: 'min(360px, calc(100vw - 24px))' }}>
                          <ModelSelectorSearch placeholder="Search models…" />
                          <ModelSelectorList
                            railLabel="Agent harnesses"
                            railItems={[{
                              id: session.agent,
                              label: agentName(session.agent),
                              icon: modelIcon(session.agent, agentName(session.agent)),
                              selected: true,
                              disabled: configPending,
                              onSelect: () => {},
                            }]}
                          />
                        </ModelSelectorContent>
                      </ModelSelectorRoot>}
                      {effortOption && <ModelSelectorEffortButton options={configChoices(effortOption).map(({ value, name }) => ({ id: value, name }))} value={effortOption.currentValue} onValueChange={(value) => void changeConfigOption(effortOption.id, value)} disabled={configPending} iconOnly />}
                    </div>}</div>
                    <div className="flex items-center gap-1.5">
                      <ComposerPrimitive.AddAttachment className="inline-flex size-8 items-center justify-center rounded-full text-muted-foreground hover:bg-accent" aria-label="Attach a file" title="Attach a file"><Paperclip size={15} /></ComposerPrimitive.AddAttachment>
                      <ComposerContext usage={contextUsage} />
                      {isRunning ? <ComposerPrimitive.Cancel className="inline-flex size-8 items-center justify-center rounded-full bg-destructive text-destructive-foreground hover:opacity-90" aria-label="Stop generating" title="Stop generating"><CircleStop size={15} /></ComposerPrimitive.Cancel> : <ComposerPrimitive.Send className="inline-flex size-8 items-center justify-center rounded-full bg-primary text-primary-foreground disabled:opacity-50" aria-label="Send message" title="Send message"><Send size={15} /></ComposerPrimitive.Send>}
                    </div>
                  </div>
                </ComposerBar>
              </ComposerPrimitive.Root>
              </ComposerPrimitive.TriggerPopoverRoot>
            </div>
          </ThreadPrimitive.ViewportFooter>
        </div>
      </ThreadPrimitive.Viewport>
    </ThreadPrimitive.Root>
    </div>
    {nativeSubagentPanel && (nativeInspectorTarget ? createPortal(nativeSubagentPanel, nativeInspectorTarget) : nativeSubagentPanel)}
  </div></AssistantRuntimeProvider>
}

