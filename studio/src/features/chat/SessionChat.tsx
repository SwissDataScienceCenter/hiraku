import { lazy, Suspense, useCallback, useContext, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import {
  ActionBarMorePrimitive, AuiIf, AssistantRuntimeProvider, AttachmentPrimitive, ComposerPrimitive,
  ActionBarPrimitive, MessagePrimitive, ThreadPrimitive, useAuiState,
  CompositeAttachmentAdapter, SimpleImageAttachmentAdapter, SimpleTextAttachmentAdapter,
  type ThreadMessageLike, type TextMessagePartComponent,
  type TriggerAdapter, type TriggerItem, type AttachmentAdapter, type CompleteAttachment, type PendingAttachment,
} from '@assistant-ui/react'
import {
  Activity, ArrowDown, Brain, ChevronDown, CircleCheck, CircleStop, Copy, FileText, FlaskConical,
  Globe, LoaderCircle, MoreHorizontal, Network, Paperclip, Pencil, Search, Send, Settings,
  TerminalSquare, Trash2, Wrench, X,
} from 'lucide-react'
import SessionStatus from '@/components/SessionStatus'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { api } from '@/lib/api'
import { useAcpConfigOptions, useAcpPermissions, useAcpRuntime, useAcpRuntimeExtras, useAcpSession, useAcpUsage } from '@hafbit/react-acp'
import { projectKeys } from '@/features/projects/queries'
import { useProjectsQuery } from '@/features/projects/queries'
import { isElicitationRequest, isPermissionRequest, permissionOptions, permissionResolution } from './event-projection'
import { HirakuAcpAdapter } from './hiraku-acp-adapter'
import { describeToolCall } from './tool-display'
import { isModeConfigOption, readSessionConfigOptions } from './config-options'
import { PermissionRequestCard } from './PermissionRequestCard'
import type { SessionConfigOption, SessionEvent, SessionEventPayload } from './types'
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
  const details = describeToolCall(part)
  const output = details.output !== undefined ? details.output : details.content
  const outputImage = findImageSource(output)
  const input = details.input
  const args = input && typeof input === 'object' ? input as Record<string, unknown> : {}
  const command = args.command ?? args.cmd
  const path = args.path ?? args.file_path ?? args.filePath
  const preview = [command, path, args.query, args.pattern, args.url].find((value) => typeof value === 'string')
  const normalized = String(details.status ?? (part.isError ? 'failed' : part.status.type)).toLowerCase()
  const failed = normalized.includes('fail') || part.isError === true
  const cancelled = normalized.includes('cancel')
  const complete = normalized.includes('complete') || normalized === 'idle'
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
  return <details className="assistant-tool-call">
    <summary>
      <span className="assistant-tool-call-icon"><Icon size={14} /></span>
      <span className="assistant-tool-call-name">{details.name.replaceAll('_', ' ')}</span>
      {details.title && <span className="assistant-tool-call-preview">{details.title}</span>}
      {typeof preview === 'string' && <span className="assistant-tool-call-preview">{preview}</span>}
      <span className={`assistant-tool-call-status ${failed ? 'failed' : complete ? 'complete' : 'running'}`} aria-label={failed ? 'Failed' : cancelled ? 'Cancelled' : complete ? 'Completed' : normalized === 'requires_action' ? 'Requires action' : 'Running'}>{failed || cancelled ? <X size={13} /> : complete ? <CircleCheck size={13} /> : <LoaderCircle size={13} className="spin" />}</span>
      <ChevronDown className="assistant-tool-call-chevron" size={14} />
    </summary>
    <div className="assistant-tool-call-content">
      <strong>Kind: {details.kind.replaceAll('_', ' ')}</strong>
      <strong>Input</strong><pre>{input === part.args ? part.argsText || JSON.stringify(input, null, 2) : JSON.stringify(input, null, 2)}</pre>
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

function AcpPermissionQueue({ events, onError }: { events: SessionEvent[]; onError: (message: string) => void }) {
  const runtimeSession = useAcpSession()
  const { pending, reply } = useAcpPermissions()
  const [submitting, setSubmitting] = useState<Set<string>>(() => new Set())
  const requests = events.filter(isPermissionRequest)
  return <div className="permission-request-list" aria-label="Permission requests">
    {requests.map((event) => {
      const permissionId = event.payload.permission_id
      const toolCall = event.payload.tool_call && typeof event.payload.tool_call === 'object'
        ? event.payload.tool_call as Record<string, unknown>
        : {}
      const toolCallId = typeof toolCall.toolCallId === 'string' ? toolCall.toolCallId : undefined
      const record = toolCallId ? runtimeSession?.permissions[toolCallId] : undefined
      const isPending = record?.status === 'pending' || pending.some((item) => item.request.toolCall.toolCallId === toolCallId)
      const recordOptions = record?.request.options.map(({ optionId, name, kind }) => ({ optionId, name, kind }))
      const options = recordOptions ?? permissionOptions(event.payload)
      const selectedId = record?.response?.outcome.outcome === 'selected'
        ? record.response.outcome.optionId
        : undefined
      const selectedOption = options.find((option) => option.optionId === selectedId)
      const resolution = record?.status === 'pending' || isPending
        ? 'pending'
        : record?.status === 'cancelled'
          ? 'cancelled'
          : selectedOption?.kind.startsWith('allow')
            ? 'allowed'
            : selectedOption?.kind.startsWith('reject')
              ? 'denied'
              : permissionResolution(events, permissionId)
      const select = async (optionId?: string) => {
        if (!toolCallId) return
        setSubmitting((current) => new Set(current).add(permissionId))
        try {
          await reply(toolCallId, optionId)
        } catch (problem) {
          onError(problem instanceof Error ? problem.message : 'Could not send permission decision')
        } finally {
          setSubmitting((current) => {
            const next = new Set(current)
            next.delete(permissionId)
            return next
          })
        }
      }
      return <PermissionRequestCard
        key={permissionId}
        request={event}
        options={options}
        resolution={resolution}
        execution={(() => {
          const status = toolCallId ? runtimeSession?.tools[toolCallId]?.value.status : undefined
          return status === 'completed' ? 'completed' : status === 'failed' ? 'failed' : status ? 'running' : 'unknown'
        })()}
        submitting={submitting.has(permissionId)}
        onSelect={(optionId) => void select(optionId)}
        onCancel={() => void select()}
      />
    })}
  </div>
}

function RuntimeAgentControls({
  session,
  pending,
  onPendingChange,
  onError,
}: {
  session: Session
  pending: boolean
  onPendingChange: (pending: boolean) => void
  onError: (message: string) => void
}) {
  const nativeOptions = useAcpConfigOptions()
  const { setConfigOption } = useAcpRuntimeExtras()
  const options = readSessionConfigOptions({ options: nativeOptions }) ?? []
  const modelOption = options.find((option) => option.type !== 'boolean' && (option.category === 'model' || (/model/i.test(option.id) && !/effort|reasoning|thought/i.test(option.id))))
  const effortOption = options.find((option) => option.type !== 'boolean' && (option.category === 'thought_level' || /effort|reasoning|thought/i.test(option.id)))
  const modeOption = options.find((option) => option.type !== 'boolean' && isModeConfigOption(option))
  const sessionModels = modelOption ? configChoices(modelOption).map(({ value, name: label }) => {
    const [, ...modelParts] = label.split(' / ')
    const name = modelParts.length ? modelParts.join(' / ') : label
    return { id: value, name, icon: modelIcon(value, name) }
  }) : []

  const change = async (configId: string, value: string) => {
    onPendingChange(true)
    try {
      await setConfigOption(configId, value)
    } catch (problem) {
      onError(problem instanceof Error ? problem.message : 'Could not update agent settings')
    } finally {
      onPendingChange(false)
    }
  }

  return <>
    {(modelOption || effortOption || modeOption) && <div className="flex flex-wrap items-center gap-2">
      {modelOption && <ModelSelectorRoot
        models={sessionModels}
        value={modelOption.currentValue}
        onValueChange={(value) => void change(modelOption.id, value)}
      >
        <ModelSelectorTrigger aria-label="Model and agent" size="sm" disabled={pending} className="h-8 max-w-full rounded-md border-0 bg-transparent px-2 text-xs">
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
              disabled: pending,
              onSelect: () => {},
            }]}
          />
        </ModelSelectorContent>
      </ModelSelectorRoot>}
      {effortOption && <ModelSelectorEffortButton options={configChoices(effortOption).map(({ value, name }) => ({ id: value, name }))} value={effortOption.currentValue} onValueChange={(value) => void change(effortOption.id, value)} disabled={pending} iconOnly />}
      {modeOption && <Select value={modeOption.currentValue} onValueChange={(value) => void change(modeOption.id, value)}>
        <SelectTrigger size="sm" aria-label="Agent mode" className="h-8 max-w-36 border-0 bg-transparent px-2 text-xs">
          <SelectValue placeholder="Mode" />
        </SelectTrigger>
        <SelectContent>{configChoices(modeOption).map(({ value, name }) => <SelectItem key={value} value={value}>{name}</SelectItem>)}</SelectContent>
      </Select>}
    </div>}
  </>
}

function RuntimeContextUsage() {
  const usage = useAcpUsage()
  const context = usage && Number.isFinite(usage.used) && Number.isFinite(usage.size) && usage.used >= 0 && usage.size > 0
    ? { used: Math.round(usage.used / 1000), total: Math.round(usage.size / 1000) }
    : undefined
  return <ComposerContext usage={context} />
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

export function SessionChat(props: { projectId: string; session: Session; chatId?: string; onRetry?: () => Promise<void> }) {
  const projects = useProjectsQuery()
  const projectPath = projects.data?.find((project) => project.id === props.projectId)?.path
  if (!projectPath) return <p className="p-6 text-sm text-muted-foreground">{projects.isLoading ? 'Loading project…' : 'Could not load the project workspace.'}</p>
  return <SessionChatBody key={`${props.session.id}:${projectPath}`} {...props} projectPath={projectPath} />
}

function SessionChatBody({ projectId, session, projectPath, onRetry }: { projectId: string; session: Session; projectPath: string; chatId?: string; onRetry?: () => Promise<void> }) {
  const nativeInspectorTarget = useContext(SessionInspectorContext)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [events, setEvents] = useState<SessionEvent[]>([])
  const [isRunning, setIsRunning] = useState(() => session.is_generating ?? false)
  const [error, setError] = useState('')
  const [configPending, setConfigPending] = useState(false)
  const [selectedNativeId, setSelectedNativeId] = useState<string | null>(null)
  const [timelineOpen, setTimelineOpen] = useState(false)
  const [stoppingNativeIds, setStoppingNativeIds] = useState<Set<string>>(() => new Set())
  const [observedNativeSessionId, setNativeSessionId] = useState(session.native_session_id)
  const nativeSessionId = session.native_session_id ?? observedNativeSessionId
  const attachmentAdapter = useMemo(() => createStudioAttachmentAdapter(), [])
  const [pendingPromptIds, setPendingPromptIds] = useState<string[]>([])
  const base = `/api/v1/projects/${projectId}/sessions/${session.id}`

  const receiveEvent = useCallback((event: SessionEvent, replay = false) => {
    // The adapter deduplicates durable event IDs and delivers replay before live SSE.
    setEvents((current) => [...current, event])
    if (event.kind === 'prompt' && event.payload.client_id) {
      setPendingPromptIds((current) => current.includes(event.payload.client_id!) ? current : [...current, event.payload.client_id!])
      setIsRunning(true)
      if (!replay) void queryClient.invalidateQueries({ queryKey: projectKeys.sessions(projectId) })
    }
    if (event.kind === 'session_config_options') {
      if (event.payload.acp_session_id) setNativeSessionId(event.payload.acp_session_id)
    }
    if (event.kind === 'agent_capabilities' && event.payload.acp_session_id) {
      setNativeSessionId(event.payload.acp_session_id)
    }
    if (event.kind === 'config_option_error') {
      if (event.payload.message === 'This ACP agent does not support session options') {
        setError('')
      } else {
        setError(typeof event.payload.message === 'string' ? event.payload.message : 'Could not update agent settings')
      }
    }
    if (event.kind === 'error' && !event.payload.client_id) {
      setError(typeof event.payload.message === 'string' ? event.payload.message : 'The agent could not complete this response')
    }
    if (['prompt_complete', 'error'].includes(event.kind) && event.payload.client_id) {
      setPendingPromptIds((current) => current.filter((id) => id !== event.payload.client_id))
      setIsRunning(false)
      if (!replay) void queryClient.invalidateQueries({ queryKey: projectKeys.sessions(projectId) })
    }
  }, [projectId, queryClient])

  const onCancel = useCallback(async () => {
    const clientId = pendingPromptIds.at(-1)
    if (!clientId) return
    try { await api(`${base}/prompt/cancel`, { method: 'POST', body: JSON.stringify({ client_id: clientId }) }) }
    catch (problem) { setError(problem instanceof Error ? problem.message : 'Could not stop generation') }
  }, [base, pendingPromptIds])

  const adapter = useMemo(() => new HirakuAcpAdapter({
    projectId,
    agent: session.agent,
    workspace: session.worktree_path ?? projectPath,
    session,
    onEvent: receiveEvent,
    onRunState: setIsRunning,
    onError: (problem) => setError(problem instanceof Error ? problem.message : 'ACP session error'),
  }), [projectId, projectPath, receiveEvent, session])
  const runtime = useAcpRuntime({
    connection: { type: 'adapter', adapter },
    workspace: { cwd: session.worktree_path ?? projectPath },
    threadId: session.id,
    adapters: { attachments: attachmentAdapter },
    onError: (problem: unknown) => setError(problem instanceof Error ? problem.message : 'ACP session error'),
  })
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
        <div className="mx-auto flex w-full max-w-200 flex-1 flex-col px-4 pt-4">
          <AuiIf condition={(state) => state.thread.isEmpty}>
            <div className="my-auto flex flex-col px-2 pb-8">
              <p className="text-2xl font-medium tracking-tight">How can I help you today?</p>
              <div className="mt-4 flex flex-col">
                {chatSuggestions.map(({ label, prompt }) => <ThreadPrimitive.Suggestion key={label} className="group flex w-full items-baseline gap-2.5 rounded-md px-2 py-2 text-left text-sm transition-colors hover:bg-foreground/3" prompt={prompt} send={false}><span className="text-muted-foreground/60 font-mono text-xs group-hover:text-foreground">&gt;</span><span>{label}</span></ThreadPrimitive.Suggestion>)}
              </div>
            </div>
          </AuiIf>
          <div className="mb-14 flex flex-col gap-y-4 empty:hidden">
            <ThreadPrimitive.Messages>
              {({ message }) => <ChatMessageRow message={message as ChatMessage} onRetry={onRetry} />}
            </ThreadPrimitive.Messages>
            <AcpPermissionQueue events={events} onError={setError} />
            {elicitationRequests.map((event) => <ElicitationCard key={event.id} event={event} base={base} onError={setError} response={events.find((reply) => reply.kind === 'elicitation_response' && reply.payload.elicitation_id === event.payload.elicitation_id)?.payload} />)}
          </div>
          <ThreadPrimitive.ScrollToBottom className="sticky bottom-24 ml-auto grid size-8 place-items-center rounded-full border bg-background text-muted-foreground shadow-sm disabled:opacity-0" aria-label="Scroll to latest message"><ArrowDown size={15} /></ThreadPrimitive.ScrollToBottom>
          <ThreadPrimitive.ViewportFooter className="sticky bottom-0 mt-auto flex flex-col bg-background pb-4 pt-4 md:pb-6">
            <div className="mx-auto w-full max-w-200">
              <ComposerPrimitive.TriggerPopoverRoot>
              <ComposerPrimitive.Root className="relative flex w-full flex-col">
                <ComposerBar className="flex w-full flex-col gap-2 rounded-2xl border-foreground/10 bg-muted/20 p-3 transition-colors focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/20">
                  <ComposerPrimitive.Attachments>{({ attachment }) => <div className="flex items-center gap-2 rounded-lg border bg-background px-2 py-1.5 text-xs"><Paperclip size={13} /><AttachmentPrimitive.Name /><AttachmentPrimitive.Remove className="ml-auto rounded p-1 hover:bg-muted" aria-label={`Remove ${attachment.name}`}><X size={13} /></AttachmentPrimitive.Remove></div>}</ComposerPrimitive.Attachments>
                  <ComposerPrimitive.Input disabled={isRunning || configPending} placeholder="Send a message…" rows={1} className="max-h-48 min-h-10 w-full resize-none bg-transparent px-2.5 py-1 text-base leading-6 outline-none placeholder:text-muted-foreground/60 disabled:cursor-not-allowed disabled:opacity-60" />
                  <ComposerPrimitive.TriggerPopover char="/" adapter={slashAdapter} className="absolute bottom-full left-2 z-50 mb-2 w-72 overflow-hidden rounded-xl border bg-popover p-1 shadow-lg">
                    <ComposerPrimitive.TriggerPopover.Action removeOnExecute onExecute={(item) => {
                      if (item.id === 'stop') void onCancel()
                      if (item.id === 'new') navigate(`/projects/${encodeURIComponent(projectId)}/chats/new`)
                      if (item.id === 'retry') void onRetry?.()
                    }} />
                    <ComposerPrimitive.TriggerPopoverItems>
                      {(items) => items.map((item, index) => <ComposerPrimitive.TriggerPopoverItem key={item.id} item={item} index={index} className="flex w-full items-start justify-between gap-3 rounded-lg px-2.5 py-2 text-left text-sm text-popover-foreground outline-none data-highlighted:bg-accent">
                        <span className="font-medium">{item.label}</span><span className="text-right text-xs text-muted-foreground">{item.description}</span>
                      </ComposerPrimitive.TriggerPopoverItem>)}
                    </ComposerPrimitive.TriggerPopoverItems>
                  </ComposerPrimitive.TriggerPopover>
                  <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                    <div className="flex flex-wrap items-center gap-2"><RuntimeAgentControls session={session} pending={configPending} onPendingChange={setConfigPending} onError={setError} /></div>
                    <div className="flex items-center gap-1.5">
                      <ComposerPrimitive.AddAttachment className="inline-flex size-8 items-center justify-center rounded-full text-muted-foreground hover:bg-accent" aria-label="Attach a file" title="Attach a file"><Paperclip size={15} /></ComposerPrimitive.AddAttachment>
                      <RuntimeContextUsage />
                      {isRunning ? <ComposerPrimitive.Cancel className="inline-flex size-8 items-center justify-center rounded-full bg-destructive text-destructive-foreground hover:opacity-90" aria-label="Stop generating" title="Stop generating"><CircleStop size={15} /></ComposerPrimitive.Cancel> : <ComposerPrimitive.Send disabled={configPending} className="inline-flex size-8 items-center justify-center rounded-full bg-primary text-primary-foreground disabled:opacity-50" aria-label="Send message" title="Send message"><Send size={15} /></ComposerPrimitive.Send>}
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

