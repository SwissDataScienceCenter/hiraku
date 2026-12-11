import { lazy, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { ColumnDef } from '@tanstack/react-table'
import { Command as CommandMenu } from 'cmdk'
import { motion } from 'motion/react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from 'recharts'
import { Group, Panel, Separator as ResizeHandle } from 'react-resizable-panels'
import { useLocation, useNavigate } from 'react-router'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import {
  ActionBarMorePrimitive, AuiIf, AssistantRuntimeProvider, AttachmentPrimitive, ComposerPrimitive,
  ActionBarPrimitive, MessagePrimitive, ThreadListItemPrimitive, ThreadListPrimitive, ThreadPrimitive, useAuiState, useExternalStoreRuntime,
  CompositeAttachmentAdapter, SimpleImageAttachmentAdapter, SimpleTextAttachmentAdapter,
  type AppendMessage, type ThreadMessageLike,
  type TextMessagePartComponent,
  type ToolCallMessagePart,
  type TriggerAdapter, type TriggerItem,
  type AttachmentAdapter, type CompleteAttachment, type PendingAttachment,
} from '@assistant-ui/react'
import {
  Activity, ArrowDown, ArrowUpDown, ArrowUpRight, Atom, BookOpen, Check, ChevronsUpDown, CircleCheck, CircleStop, Copy, FileText, Folder, FolderPlus, Settings,
  ChevronDown, ChevronRight, CircleHelp, Cpu, Moon,
  FlaskConical, Layers3, LoaderCircle, Bot, Database, Server, KeyRound,
  Menu, MoreHorizontal, Network, Paperclip, PanelLeftClose, PanelLeftOpen, Plus, RefreshCw, Search, Send, ShieldCheck,
  Sparkles, Sun, TerminalSquare, Trash2, Wrench, X,
} from 'lucide-react'
import DataTable from '@/components/DataTable'
import PageHeading from '@/components/PageHeading'
import SessionStatus from '@/components/SessionStatus'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader,
  DialogTitle, DialogTrigger,
} from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Tooltip as AppTooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import { chatSuggestions } from '@/lib/chat-suggestions'
import modelIcon from '@/lib/model-icon'
import { agentName } from '@/lib/agent-name'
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
import { StreamingText } from '../@/components/assistant-ui/elements/streaming-text'
import { TypingIndicator } from '../@/components/assistant-ui/elements/typing-indicator'
import { ErrorState } from '../@/components/assistant-ui/elements/error-state'
import { AgentPlan } from '../@/components/assistant-ui/elements/agent-plan'
import { ToolTimeline } from '../@/components/assistant-ui/elements/tool-timeline'
import { ToolGroup } from '../@/components/assistant-ui/elements/tool-group.aui'
import { Image as AssistantImage } from '../@/components/assistant-ui/elements/image'
import { ComposerBar, ComposerContext } from '../@/components/assistant-ui/elements/composer'
import { ConversationMapAui } from '../@/components/assistant-ui/elements/conversation-map.aui'
import { ApprovalCard } from '../@/components/assistant-ui/elements/approval-card'
import { ElicitationForm, type ElicitationField } from '../@/components/assistant-ui/elements/elicitation-form'
import { useTheme, type ThemeChoice } from '@/lib/theme'
import MarkdownContent from '@/components/MarkdownContent'
import RecordDetailPage from '@/pages/RecordDetailPage'
import ChatCreatePage from '@/pages/ChatCreatePage'
import ChatSessionPage from '@/pages/ChatSessionPage'
import WorkflowsPage from '@/pages/WorkflowsPage'
import SessionInspectorContext from '@/pages/SessionInspectorContext'
import {
  ModelSelectorContent, ModelSelectorEffortButton, ModelSelectorList, ModelSelectorRoot, ModelSelectorSearch,
  ModelSelectorTrigger, ModelSelectorValue,
} from '../@/components/assistant-ui/elements/model-selector'
import type { ChatPromptAttachment, LocalRuntime, RecordItem, ResearchChat, Session } from '@/types/studio'
import './App.css'

type Project = { id: string; name: string; path: string; created_at: string }
type JobResult = { logs?: { stdout?: string | null; stderr?: string | null }; error?: string }
type LeaderboardInfo = { name: string; source_type: 'csv' | 'mlflow' | 'wandb' | 'unknown'; metrics: { name: string; direction?: 'minimize' | 'maximize' }[] | null }
type LeaderboardRun = Record<string, unknown> & { id: string; url?: string | null; record_id?: string | null; metrics?: Record<string, unknown>; params?: Record<string, unknown>; commit?: string | null; timestamp?: string | null }
type Job = {
  id: string; record_id?: string; executor: string
  command: string[]; state: string; result?: JobResult; updated_at: string
}
type StoredChatMessage = { id: string; role: 'user' | 'assistant'; content: string; client_id?: string | null; session_id?: string | null; created_at: string }
type PromptAttachment = ChatPromptAttachment
type SessionEvent = {
  id: number; source: string; kind: string; payload: SessionEventPayload; created_at?: string
}
type SessionContentPart = {
  type?: string; text?: string; content?: SessionContentPart | SessionContentPart[]
  data?: string; mimeType?: string; mime_type?: string; uri?: string
  resource?: { blob?: string; mimeType?: string; uri?: string }
}
type SessionEventPayload = {
  client_id?: string; message_id?: string; text?: string; messageId?: string; message?: string
  options?: unknown[]
  acp_session_id?: string; sessionId?: string; title?: string; description?: string
  used?: number; size?: number
  state?: { state?: string; stopReason?: string } | null
  capabilities?: { cancel?: Record<string, unknown> | null } | null
  cwd?: string | null; toolCallId?: string; toolCall?: Record<string, unknown>; status?: string
  entries?: { content?: string; status?: string }[]
  content?: string | SessionContentPart | SessionContentPart[]
  attachments?: PromptAttachment[]
  permission_id?: string; tool_call?: unknown; elicitation_id?: string; request_id?: string
  option_id?: string | null; cancel?: boolean
  mode?: { requestedSchema?: { properties?: Record<string, { type?: string; title?: string; description?: string; enum?: unknown[]; default?: unknown }>; required?: string[] }; url?: string; [key: string]: unknown }
  response_data?: Record<string, string | number | boolean | string[]>; action?: 'accept' | 'decline' | 'cancel'
}
type SessionConfigChoice = { value: string; name: string }
type SessionConfigGroup = { group: string; name: string; options: SessionConfigChoice[] }
type SessionConfigOption = {
  id: string; name: string; category?: string | null; type?: string
  currentValue: string; options: (SessionConfigChoice | SessionConfigGroup)[]
}
function configChoices(option: SessionConfigOption) {
  return option.options.flatMap((choice) => 'group' in choice ? choice.options : [choice])
}
type NativeSubagent = {
  id: string; title?: string; description?: string; state?: SessionEventPayload['state']
  capabilities?: SessionEventPayload['capabilities']; cwd?: string | null
}
type ACPPermissionOption = { optionId: string; name: string; kind: 'allow_once' | 'allow_always' | 'reject_once' | 'reject_always' }
function permissionOptions(payload: SessionEventPayload): ACPPermissionOption[] {
  return (payload.options ?? []).filter((option): option is ACPPermissionOption => {
    if (!option || typeof option !== 'object') return false
    const value = option as Partial<ACPPermissionOption>
    return typeof value.optionId === 'string' && typeof value.name === 'string'
      && ['allow_once', 'allow_always', 'reject_once', 'reject_always'].includes(value.kind ?? '')
  })
}
function isPermissionRequest(event: SessionEvent): event is SessionEvent & { payload: SessionEventPayload & { permission_id: string } } {
  return event.kind === 'permission_request' && typeof event.payload.permission_id === 'string'
}
function isElicitationRequest(event: SessionEvent): event is SessionEvent & { payload: SessionEventPayload & { elicitation_id: string; request_id: string } } {
  return event.kind === 'elicitation_request' && typeof event.payload.elicitation_id === 'string' && typeof event.payload.request_id === 'string'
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
type Section = 'Overview' | 'Records' | 'Chats' | 'Jobs' | 'Workflows' | 'Leaderboards' | 'Compute'

function routeFrom(pathname: string) {
  const match = pathname.match(/^\/projects\/([^/]+)(?:\/(overview|records|chats|jobs|workflows|leaderboards|compute|settings)(?:\/(.*))?)?\/?$/)
  const section = match?.[2]
  const tail = match?.[3]?.split('/').map(decodeURIComponent).join('/') ?? ''
  return {
    isSettings: section === 'settings',
    projectId: match ? decodeURIComponent(match[1]) : '',
    section: section ?? (match ? 'overview' : undefined),
    recordId: section === 'records' ? tail : '',
    chatId: section === 'chats' && tail !== 'new' ? tail : '',
    isNewChat: section === 'chats' && tail === 'new',
    workflowId: section === 'workflows' && tail ? tail : '',
  }
}

const projectPath = (id: string) => `/projects/${encodeURIComponent(id)}`
const sectionPath = (id: string, section: Section) =>
  section === 'Overview' ? projectPath(id) : `${projectPath(id)}/${section.toLowerCase()}`
const recordsPath = (id: string) => `${projectPath(id)}/records`
const chatsPath = (id: string) => `${projectPath(id)}/chats`
const recordPath = (projectId: string, recordId: string) =>
  `${recordsPath(projectId)}/${recordId.split('/').map(encodeURIComponent).join('/')}`
const chatPath = (projectId: string, chatId: string, sessionId: string) =>
  `${chatsPath(projectId)}/${encodeURIComponent(chatId)}?session=${encodeURIComponent(sessionId)}`

class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (!response.ok) {
    const problem = await response.json().catch(() => null)
    throw new ApiError(problem?.detail ?? `${response.status} ${response.statusText}`, response.status)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

const navGroups: { label: string; items: { section: Section; label: string; icon: typeof Atom; disabled?: boolean }[] }[] = [
  { label: 'Project', items: [
    { section: 'Overview', label: 'Overview', icon: Layers3 },
    { section: 'Records', label: 'Records', icon: BookOpen },
    { section: 'Jobs', label: 'Jobs', icon: TerminalSquare },
    { section: 'Workflows', label: 'Workflows', icon: Network },
    { section: 'Leaderboards', label: 'Leaderboards', icon: Activity, disabled: true },
  ] },
  { label: 'Chats', items: [] },
]
function sessionIndicator(session: Session) {
  if (session.waiting_for_input) return { tone: 'waiting', label: 'Waiting for input' }
  if (['queued', 'starting', 'active', 'running', 'cancel_requested'].includes(session.status)) return { tone: 'running', label: session.status.replaceAll('_', ' ') }
  if (['failed', 'error', 'interrupted'].includes(session.status)) return { tone: 'failed', label: session.status }
  return { tone: 'idle', label: session.status === 'completed' ? 'Idle' : session.status.replaceAll('_', ' ') }
}

function SidebarChats({ projectId, chats, activeChatId, activeSessionId, onCreate, onOpen, onDelete }: { projectId: string; chats: ResearchChat[]; activeChatId: string; activeSessionId?: string; onCreate: () => void; onOpen: (chat: ResearchChat, session: Session) => void; onDelete: (chat: ResearchChat) => void }) {
  const [query, setQuery] = useState('')
  const shown = useMemo(() => chats.filter((chat) =>
    `${chat.title} ${chat.objective} ${chat.sessions.map((session) => `${session.agent} ${session.objective}`).join(' ')}`
      .toLowerCase().includes(query.trim().toLowerCase())), [chats, query])
  const chatsById = useMemo(() => new Map(shown.map((chat) => [chat.id, chat])), [shown])
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: [], isRunning: false, convertMessage: (message) => message,
    onNew: async () => undefined, onCancel: async () => undefined,
    adapters: { threadList: {
      threads: shown.map((chat) => ({ id: chat.id, remoteId: chat.id, status: 'regular' as const, title: chat.title })),
      onSwitchToThread: (id) => {
        const chat = chatsById.get(id)
        const primary = chat?.sessions.find((session) => !session.parent_session_id)
        if (chat && primary) onOpen(chat, primary)
      },
      onSwitchToNewThread: onCreate,
    } },
  })

  return <AssistantRuntimeProvider runtime={runtime}><TooltipProvider delayDuration={350}>
    <ThreadListPrimitive.Root className="session-nav-list" aria-label="Recent agent sessions">
      <ThreadListPrimitive.New className="session-nav-create"><Plus size={14} />New session</ThreadListPrimitive.New>
      {chats.length > 0 && <label className="session-nav-search"><Search size={13} /><Input aria-label="Search sessions" placeholder="Search sessions" value={query} onChange={(event) => setQuery(event.target.value)} /></label>}
      {shown.length ? <ThreadListPrimitive.Items>{({ threadListItem }) => {
        const chat = chatsById.get(threadListItem.id)
        if (!chat) return null
        const primary = chat.sessions.find((session) => !session.parent_session_id)
        const children = chat.sessions.filter((session) => session.parent_session_id)
        if (!primary) return null
        const state = sessionIndicator(primary)
        return <div className="session-nav-group" key={chat.id}>
          <ThreadListItemPrimitive.Root className={cn('session-nav-item', 'thread-list-item', chat.id === activeChatId && !activeSessionId && 'active')} aria-current={chat.id === activeChatId && !activeSessionId ? 'page' : undefined}>
            <AppTooltip>
              <TooltipTrigger asChild><ThreadListItemPrimitive.Trigger className="session-nav-trigger" title={chat.title}>
                <span className={`session-nav-status ${state.tone}`} title={state.label} aria-label={state.label} />
                <ThreadListItemPrimitive.Title fallback="Untitled session" />
              </ThreadListItemPrimitive.Trigger></TooltipTrigger>
              <TooltipContent side="right" align="start" sideOffset={8} className="chat-hover-preview">
                <strong className="chat-hover-title">{chat.title}</strong>
                {chat.objective && <p className="chat-hover-objective">{chat.objective}</p>}
                <div className="chat-hover-divider" />
                <div className="chat-hover-section-heading">Sessions <span>{chat.sessions.length}</span></div>
                <div className="chat-hover-sessions">{chat.sessions.slice(0, 3).map((item) => {
                  const itemState = sessionIndicator(item)
                  return <div className="chat-hover-session" key={item.id}>
                    <span className={`session-nav-status ${itemState.tone}`} />
                    <span className="chat-hover-agent">{agentName(item.agent)}</span>
                    <span className="chat-hover-status">{itemState.label}</span>
                    <time>{timeAgo(item.updated_at)}</time>
                  </div>
                })}</div>
                {chat.sessions.length > 3 && <small className="chat-hover-more">and {chat.sessions.length - 3} more</small>}
              </TooltipContent>
            </AppTooltip>
            <ChatActions projectId={projectId} chat={chat} onDeleted={() => onDelete(chat)} />
          </ThreadListItemPrimitive.Root>
          {children.map((session) => {
            const childState = sessionIndicator(session)
            const name = session.objective?.split('\n', 1)[0]?.trim() || 'Delegated agent'
            return <button key={session.id} className={cn('session-nav-item child', activeChatId === chat.id && activeSessionId === session.id && 'active')} title={name} onClick={() => onOpen(chat, session)}>
              <span className={`session-nav-status ${childState.tone}`} title={childState.label} aria-label={childState.label} /><span>{name}</span>
            </button>
          })}
        </div>
      }}</ThreadListPrimitive.Items> : <p className="session-nav-empty">{chats.length ? 'No matching sessions' : 'No sessions yet'}</p>}
    </ThreadListPrimitive.Root>
  </TooltipProvider></AssistantRuntimeProvider>
}
const commandEntries: { label: string; section: Section; icon: typeof Atom }[] = [
  ...navGroups.flatMap((group) => group.items.filter((item) => !item.disabled)),
]

function timeAgo(value: string) {
  const seconds = Math.max(0, Math.floor((Date.now() - new Date(value).getTime()) / 1000))
  if (seconds < 60) return 'just now'
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  return `${Math.floor(seconds / 86400)}d ago`
}

function StatusPill({ state }: { state: string }) {
  const normalized = state.toLowerCase()
  const tone = normalized.includes('complete') || normalized === 'ready' || normalized === 'online'
    ? 'green'
    : normalized.includes('fail') || normalized.includes('cancel')
      ? 'red'
      : normalized.includes('active') || normalized.includes('running') || normalized.includes('starting')
        ? 'blue'
        : 'amber'
  return <span className={`status-pill ${tone}`}><span />{state.replaceAll('_', ' ').toLowerCase()}</span>
}

function ThemeToggle({ theme, setTheme }: { theme: ThemeChoice; setTheme: (choice: ThemeChoice) => void }) {
  const dark = theme === 'dark' || (theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches)
  return <button className="icon-button" aria-label={`Switch to ${dark ? 'light' : 'dark'} theme`} title={`Switch to ${dark ? 'light' : 'dark'} theme`} aria-pressed={dark} onClick={() => setTheme(dark ? 'light' : 'dark')}>
    {dark ? <Sun size={16} /> : <Moon size={16} />}
  </button>
}

function Brand({ onClick }: { onClick: () => void }) {
  return <button type="button" className="brand-lockup" aria-label="Hiraku Studio home" title="Hiraku Studio home" onClick={onClick}><span className="brand-mark"><Atom size={17} strokeWidth={1.8} /></span><span>hiraku<span className="brand-studio">studio</span></span></button>
}

function JobDialog({ projectId, runtime, records, onCreated }: { projectId: string; runtime: LocalRuntime | null; records: RecordItem[]; onCreated: () => void }) {
  const [open, setOpen] = useState(false)
  const executors = runtime?.capabilities.filter((capability) => !capability.startsWith('acp:')) ?? []
  const [executor, setExecutor] = useState('local-detached')
  const selectedExecutor = executors.includes(executor) ? executor : executors[0] ?? ''
  const [recordId, setRecordId] = useState('')
  const [command, setCommand] = useState('python train.py')
  const [error, setError] = useState('')
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setError('')
    try {
      await api(`/api/v1/projects/${projectId}/jobs`, { method: 'POST', body: JSON.stringify({ executor: selectedExecutor, record_id: recordId || null, command: command.split(/\s+/).filter(Boolean) }) })
      setOpen(false); onCreated()
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not submit job') }
  }
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild><Button><Plus size={15} /> New job</Button></DialogTrigger>
    <DialogContent><DialogHeader><DialogTitle>Submit a job</DialogTitle><DialogDescription>Run this command from the selected local project.</DialogDescription></DialogHeader>
      <form onSubmit={submit} className="dialog-form"><Label htmlFor="job-command">Command</Label><Input id="job-command" value={command} onChange={(event) => setCommand(event.target.value)} placeholder="python train.py --seed 42" required />
        <Label htmlFor="job-executor">Compute environment</Label><select id="job-executor" value={selectedExecutor} onChange={(event) => setExecutor(event.target.value)}>{executors.map((name) => <option key={name} value={name}>{name === 'local-detached' ? 'This computer · local PSI/J' : name}</option>)}</select>
        <Label htmlFor="job-record">Research record</Label><select id="job-record" value={recordId} onChange={(event) => setRecordId(event.target.value)}><option value="">Unattributed</option>{records.map((record) => <option key={record.id} value={record.id}>{record.title || record.id}</option>)}</select>
        {error && <p className="form-error">{error}</p>}<DialogFooter><Button disabled={!runtime || !selectedExecutor || !command.trim()}><Send size={15} /> Submit job</Button></DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
}

function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const route = routeFrom(location.pathname)
  const [theme, setTheme] = useTheme()
  const [projects, setProjects] = useState<Project[]>([])
  const [projectId, setProjectId] = useState(route.projectId || localStorage.getItem('hiraku-studio-project') || '')
  const [records, setRecords] = useState<RecordItem[]>([])
  const [jobs, setJobs] = useState<Job[]>([])
  const [runtime, setRuntime] = useState<LocalRuntime | null>(null)
  const runners = runtime ? [runtime] : []
  const [chats, setChats] = useState<ResearchChat[]>([])
  const [manualSection, setManualSection] = useState<Section>('Overview')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [mobileNav, setMobileNav] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [syncState, setSyncState] = useState<'connecting' | 'connected' | 'error'>('connecting')
  const [commandOpen, setCommandOpen] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const [addProjectOpen, setAddProjectOpen] = useState(false)
  const [projectNameInput, setProjectNameInput] = useState('')
  const [projectPathInput, setProjectPathInput] = useState('')

  const loadProjects = useCallback(async () => {
    try {
      const projectList = await api<Project[]>('/api/v1/projects')
      setProjects(projectList); setError('')
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : 'Studio API is unavailable')
    } finally { setLoading(false) }
  }, [])

  const loadProject = useCallback(async () => {
    // `projectId` may come from localStorage before project discovery finishes.
    // Wait until the selected project is confirmed so a stale saved ID does not
    // trigger requests for a project that no longer exists.
    if (!projectId || !projects.some((item) => item.id === projectId)) return
    localStorage.setItem('hiraku-studio-project', projectId)
    try {
      const results = await Promise.allSettled([
        api<RecordItem[]>(`/api/v1/projects/${projectId}/records`),
        api<Job[]>(`/api/v1/projects/${projectId}/jobs`),
        api<LocalRuntime>(`/api/v1/projects/${projectId}/runtime`),
        api<Session[]>(`/api/v1/projects/${projectId}/sessions`),
      ])
      const [recordResult, jobResult, runnerResult, chatResult] = results
      if (recordResult.status === 'fulfilled') {
        setRecords(recordResult.value)
      }
      if (jobResult.status === 'fulfilled') setJobs(jobResult.value)
      if (runnerResult.status === 'fulfilled') setRuntime(runnerResult.value)
      if (chatResult.status === 'fulfilled') {
        const sessions = chatResult.value
        setChats(sessions.filter((session) => !session.parent_session_id && session.objective.trim()).map((session) => ({
          id: session.id, title: session.title, objective: session.objective,
          created_at: session.created_at,
          updated_at: session.updated_at, sessions: [session, ...sessions.filter((child) => child.parent_session_id === session.id)],
        })))
      }
      const failure = results.find((result) => result.status === 'rejected')
      if (failure?.status === 'rejected') throw failure.reason
      setSyncState('connected')
      setError('')
    } catch (issue) {
      setSyncState('error')
      setError(issue instanceof Error ? issue.message : 'Could not load project')
    }
  }, [projectId, projects])

  useEffect(() => { void Promise.resolve().then(loadProjects) }, [loadProjects])
  useEffect(() => {
    setProjectId(projects.some((item) => item.id === route.projectId) ? route.projectId : '')
  }, [projects, route.projectId])
  useEffect(() => { void Promise.resolve().then(loadProject) }, [loadProject])
  useEffect(() => {
    if (!projectId) return
    const timer = window.setInterval(() => { void loadProject() }, 8000)
    return () => window.clearInterval(timer)
  }, [loadProject, projectId])
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setCommandOpen(true)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const project = projects.find((item) => item.id === projectId)
  const backendStatusLabel = syncState === 'error' ? 'Failed to connect' : syncState === 'connecting' ? 'Connecting' : 'Connected'
  const section: Section = route.section && route.section !== 'settings'
    ? route.section[0].toUpperCase() + route.section.slice(1) as Section
    : manualSection
  const visibleRecords = useMemo(() => records.filter((item) => `${item.title ?? ''} ${item.id} ${item.type} ${item.tags?.join(' ') ?? ''}`.toLowerCase().includes(search.toLowerCase())), [records, search])
  const pageRecord = route.recordId ? records.find((record) => record.id === route.recordId) : undefined
  const pageChat = route.chatId ? chats.find((chat) => chat.id === route.chatId) : undefined
  const pageSessionId = new URLSearchParams(location.search).get('session')
  const primarySession = pageChat?.sessions.find((session) => !session.parent_session_id)
  const pageSession = pageChat?.sessions.find((session) => session.id === pageSessionId)
    ?? primarySession
  const activeJobs = jobs.filter((job) => ['queued', 'dispatched', 'active', 'running'].includes(job.state.toLowerCase())).length

  function goToSection(destination: Section) {
    setManualSection(destination)
    setMobileNav(false)
    if (!projectId) return
    navigate(sectionPath(projectId, destination))
  }

  function changeProject(id: string) {
    const destination = route.projectId ? section : 'Overview'
    setManualSection(destination)
    setProjectId(id)
    navigate(sectionPath(id, destination))
  }

  async function addProject(event: React.FormEvent) {
    event.preventDefault()
    setError('')
    try {
      const added = await api<Project & { path: string }>('/api/v1/projects', {
        method: 'POST',
        body: JSON.stringify({
          name: projectNameInput.trim(),
          path: projectPathInput.trim(),
          initialize: true,
          install_skills: false,
          install_mcp: false,
        }),
      })
      setAddProjectOpen(false)
      setProjectNameInput('')
      setProjectPathInput('')
      await loadProjects()
      changeProject(added.id)
      navigate(projectPath(added.id))
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : 'Could not open folder')
    }
  }

  function openRecord(record: RecordItem) {
    if (project) navigate(recordPath(project.id, record.id))
  }

  function openChat(chat: ResearchChat, session: Session) {
    if (project) navigate(chatPath(project.id, chat.id, session.id))
  }

  const prepareChat = useCallback(async (input: { agent: string }) => {
    if (!projectId) throw new Error('Project is unavailable')
    return api<Session>(`/api/v1/projects/${projectId}/sessions`, {
      method: 'POST', body: JSON.stringify(input),
    })
  }, [projectId])

  const discardChatDraft = useCallback(async (chatId: string) => {
    if (!projectId) return
    try {
      await api(`/api/v1/projects/${projectId}/sessions/${chatId}`, { method: 'DELETE' })
    } catch {
      // A draft may already have been promoted or removed while its page unmounts.
    }
  }, [projectId])

  const createChat = useCallback(async (input: { session_id: string; objective: string; config_options: { config_id: string; value: string }[]; attachments: ChatPromptAttachment[] }) => {
    if (!projectId) return
    const { session_id } = input
    for (const option of input.config_options) {
      await api(`/api/v1/projects/${projectId}/sessions/${session_id}/config-option`, { method: 'POST', body: JSON.stringify(option) })
    }
    await api(`/api/v1/projects/${projectId}/sessions/${session_id}/prompt`, {
      method: 'POST', body: JSON.stringify({ text: input.objective, client_id: crypto.randomUUID(), attachments: input.attachments }),
    })
    await loadProject()
    navigate(chatPath(projectId, session_id, session_id))
  }, [loadProject, navigate, projectId])

  async function retryInterruptedChat(chatId: string) {
    if (!project) return
    const result = await api<{ session_id: string }>(
      `/api/v1/projects/${project.id}/sessions/${chatId}/retry`, { method: 'POST' },
    )
    await loadProject()
    navigate(chatPath(project.id, chatId, result.session_id))
  }

  async function renameChat(chatId: string, title: string) {
    if (!project) throw new Error('Project is unavailable')
    const updated = await api<Session>(`/api/v1/projects/${project.id}/sessions/${chatId}`, {
      method: 'PATCH', body: JSON.stringify({ title }),
    })
    setChats((current) => current.map((chat) => chat.id === chatId ? { ...chat, title: updated.title } : chat))
  }

  if (loading) return <div className="workspace-skeleton" role="status"><span className="sr-only">Opening your workspace…</span><aside aria-hidden="true"><i className="skeleton-brand" /><i className="skeleton-project" /><i className="skeleton-nav" /><i className="skeleton-nav" /><i className="skeleton-nav" /><i className="skeleton-nav" /></aside><main aria-hidden="true"><i className="skeleton-topbar" /><i className="skeleton-heading" /><div className="skeleton-stats"><i /><i /><i /><i /></div><div className="skeleton-panels"><i /><i /></div></main></div>

  return (
    <div className="studio-shell">
      {project && <aside id="project-sidebar" className={cn('sidebar', mobileNav && 'sidebar-open', sidebarCollapsed && 'sidebar-collapsed')}>
        <div className="project-nav">
          <div className="project-nav-head"><strong>{projects.find((item) => item.id === projectId)?.name ?? 'Projects'}</strong><button className="icon-button sidebar-toggle" onClick={() => setSidebarCollapsed((collapsed) => !collapsed)} aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!sidebarCollapsed} aria-controls="project-sidebar">{sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}</button><button className="icon-button close-nav" onClick={() => setMobileNav(false)} aria-label="Close navigation"><X size={17} /></button></div>
          {navGroups.map(({ label: group, items }) => <nav className="main-nav" aria-label={`${group} navigation`} key={group}>
            <span className="sidebar-section-label">{group}</span>
            {items.map(({ section: destination, label, icon: Icon, disabled }) => <button key={destination} aria-label={label} title={disabled ? `${label} (coming soon)` : label} disabled={disabled || !projectId} aria-current={section === destination ? 'page' : undefined} className={cn('nav-link', section === destination && 'nav-active')} onClick={() => goToSection(destination)}><Icon size={16} /><span>{label}</span>{destination === 'Jobs' && activeJobs > 0 && <span className="nav-count">{activeJobs}</span>}</button>)}
            {group === 'Chats' && <SidebarChats projectId={projectId} chats={chats} activeChatId={pageChat?.id ?? ''} activeSessionId={pageSession?.id} onCreate={() => navigate(`${chatsPath(projectId)}/new`)} onOpen={openChat} onDelete={(chat) => { void loadProject(); if (chat.id === pageChat?.id) navigate(projectPath(projectId)) }} />}
          </nav>)}
          <div className="sidebar-spacer" />
          <button className="nav-link" aria-label="Settings" title="Settings" aria-current={route.isSettings ? 'page' : undefined} disabled={!projectId} onClick={() => navigate(`${projectPath(projectId)}/settings`)}><Settings size={16} /><span>Settings</span></button>
        </div>
      </aside>}
      {mobileNav && <button aria-label="Close menu" className="mobile-scrim" onClick={() => setMobileNav(false)} />}
      <main className="main-area">
        <header className="topbar">
          <div className="breadcrumbs"><button className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setMobileNav(true)}><Menu size={18} /></button><Brand onClick={() => navigate('/')} /><span className="header-divider" aria-hidden="true" /><DropdownMenu>
            <DropdownMenuTrigger asChild><button className="header-project-trigger" aria-label={`Select project, current project ${project?.name ?? 'none'}`}>{project?.name ?? 'Projects'}<ChevronsUpDown size={14} aria-hidden="true" /></button></DropdownMenuTrigger>
            <DropdownMenuContent align="start" sideOffset={10} className="header-project-menu">
              <DropdownMenuLabel>Your projects</DropdownMenuLabel>
              <DropdownMenuRadioGroup value={projectId} onValueChange={changeProject}>
                {projects.map((item) => <DropdownMenuRadioItem key={item.id} value={item.id} className="header-project-item"><Folder size={15} aria-hidden="true" /><span>{item.name}</span></DropdownMenuRadioItem>)}
              </DropdownMenuRadioGroup>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => { navigate('/'); setAddProjectOpen(true) }}><Plus size={15} aria-hidden="true" />New project</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>{project && <><ChevronRight size={14} aria-hidden="true" /><strong>{route.isSettings ? 'Settings' : route.isNewChat ? 'New session' : route.recordId ? pageRecord?.title ?? route.recordId : pageChat?.title ?? (section === 'Overview' ? 'Overview' : section)}</strong></>}</div>
          <button className="command-trigger navbar-search-trigger" onClick={() => setCommandOpen(true)}><Search size={16} /> <span>Jump to…</span><kbd>⌘ K</kbd></button>
          <div className="topbar-actions"><TooltipProvider delayDuration={150}><AppTooltip><TooltipTrigger asChild><div className={cn('connection-state', syncState === 'error' && 'connection-error', syncState === 'connecting' && 'connection-pending')} role="status" aria-label={`Studio API ${backendStatusLabel.toLowerCase()}`} tabIndex={0}><span />{backendStatusLabel}</div></TooltipTrigger><TooltipContent side="bottom">Studio API · {backendStatusLabel}</TooltipContent></AppTooltip></TooltipProvider><ThemeToggle theme={theme} setTheme={setTheme} /><button className="icon-button" aria-label="Help" title="Help" onClick={() => setHelpOpen(true)}><CircleHelp size={16} /></button><Avatar className="top-avatar" title="Local Studio account"><AvatarFallback>LR</AvatarFallback></Avatar></div>
        </header>

        <motion.div key={`${location.pathname}${location.search}`} className="page-scroll" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.16 }}>
          {error && <div className="inline-error" role="alert"><span>{error}</span><button onClick={() => void loadProject()}><Activity size={14} /> Retry</button></div>}
          {!project ? <ProjectDirectory projects={projects} onOpen={changeProject} onCreate={() => setAddProjectOpen(true)} /> : <>
            {route.isSettings ? <SettingsPage projectId={project.id} runners={runners} /> : route.section === 'records' && route.recordId ? <RecordDetailPage record={records.find((record) => record.id === route.recordId) ?? records[0]} records={records} onBack={() => navigate(recordsPath(project.id))} onRecord={openRecord} /> : route.section === 'records' ? <RecordsPage records={visibleRecords} search={search} setSearch={setSearch} onRecord={openRecord} /> : route.section === 'workflows' ? <WorkflowsPage projectId={project.id} workflowId={route.workflowId || undefined} onOpenSession={(sessionId) => { const match = chats.flatMap((chat) => chat.sessions.map((session) => ({ chat, session }))).find(({ session }) => session.id === sessionId); if (match) openChat(match.chat, match.session); else navigate(`${chatsPath(project.id)}/${encodeURIComponent(sessionId)}?session=${encodeURIComponent(sessionId)}`) }} /> : route.isNewChat ? <ChatCreatePage projectId={project.id} runners={runners} onBack={() => navigate(projectPath(project.id))} onPrepare={prepareChat} onDiscard={discardChatDraft} onCreate={createChat} /> : route.chatId && pageChat && primarySession ? <ChatSessionPage primarySession={primarySession} title={pageChat.title} description={pageChat.objective} status={primarySession.status} runner="This computer" worktree={primarySession.worktree_path} delegatedAgents={pageChat.sessions.filter((session) => session.parent_session_id)} selectedAgent={pageSession?.parent_session_id ? pageSession : undefined} selectedAgentRunner="This computer" selectedAgentWorktree={pageSession?.worktree_path} selectedAgentContent={pageSession?.parent_session_id && pageSession ? <SessionChat key={pageSession.id} projectId={project.id} session={pageSession} chatId={pageChat.id} /> : undefined} onCloseAgent={() => openChat(pageChat, primarySession)} onOpenAgent={(session) => openChat(pageChat, session)} onStopAgent={async (session) => { await api(`/api/v1/projects/${project.id}/sessions/${session.id}/cancel`, { method: 'POST' }); await loadProject() }} onRetry={() => retryInterruptedChat(pageChat.id)} onRename={(title) => renameChat(pageChat.id, title)}><SessionChat key={primarySession.id} projectId={project.id} session={primarySession} chatId={pageChat.id} onRetry={() => retryInterruptedChat(pageChat.id)} /></ChatSessionPage> : section === 'Overview' && <Overview project={project} records={records} jobs={jobs} chats={chats} runners={runners} setSection={goToSection} onRecord={openRecord} onRefresh={() => void loadProject()} />}
            {route.section === 'jobs' && <JobsPage jobs={jobs} runners={runners} projectId={project.id} records={records} refresh={() => void loadProject()} />}
            {route.section === 'leaderboards' && <LeaderboardsPage key={project.id} projectId={project.id} />}
            {route.section === 'compute' && <ComputePage runners={runners} />}
          </>}
        </motion.div>
      </main>

      <Dialog open={helpOpen} onOpenChange={setHelpOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Studio help</DialogTitle>
            <DialogDescription>Quick tips for working in this research workspace.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 text-sm">
            <section><h3 className="font-medium">Agent sessions</h3><p className="text-muted-foreground">Choose New session, select a model, and describe what you want to investigate.</p></section>
            <section><h3 className="font-medium">Records and runs</h3><p className="text-muted-foreground">Browse project records, then use Jobs or Compute to review command runs and agent sessions.</p></section>
            <section><h3 className="font-medium">Quick navigation</h3><p className="text-muted-foreground">Use Jump to… or press ⌘ K to move between workspace sections.</p></section>
            <p className="text-muted-foreground">Chat history stays in the local Studio database. Agent work happens in project worktrees.</p>
          </div>
        </DialogContent>
      </Dialog>
      <Dialog open={addProjectOpen} onOpenChange={setAddProjectOpen}>
        <DialogContent className="project-dialog-content">
          <DialogHeader><DialogTitle>Create or open a project</DialogTitle><DialogDescription>Choose a local folder. Existing Hiraku projects are registered without changing their files.</DialogDescription></DialogHeader>
          <form className="dialog-form" onSubmit={(event) => void addProject(event)}>
            <Label htmlFor="project-name">Project name</Label>
            <Input id="project-name" autoFocus value={projectNameInput} onChange={(event) => setProjectNameInput(event.target.value)} placeholder="my-project" required />
            <Label htmlFor="project-folder-path">Location</Label>
            <Input id="project-folder-path" value={projectPathInput} onChange={(event) => setProjectPathInput(event.target.value)} placeholder="~/hiraku/my-project" required />
            <DialogFooter><Button disabled={!projectNameInput.trim() || !projectPathInput.trim()}><FolderPlus size={15} /> Create or open project</Button></DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
      <Dialog open={commandOpen} onOpenChange={setCommandOpen}><DialogContent className="command-dialog"><DialogHeader><DialogTitle>Go to</DialogTitle><DialogDescription>Search project, workspace, and administration views.</DialogDescription></DialogHeader><CommandMenu label="Studio navigation"><CommandMenu.Input autoFocus aria-label="Search Studio navigation" placeholder="Type a view name…" /><CommandMenu.List className="command-list"><CommandMenu.Empty>No matching views.</CommandMenu.Empty>{commandEntries.map(({ label, section: destination, icon: Icon }) => <CommandMenu.Item key={label} value={label} onSelect={() => { goToSection(destination); setCommandOpen(false) }}><Icon size={16} />{label}<kbd>Enter</kbd></CommandMenu.Item>)}</CommandMenu.List></CommandMenu></DialogContent></Dialog>
    </div>
  )
}

function SettingsPage({ projectId, runners }: { projectId: string; runners: LocalRuntime[] }) {
  const [runnerRows, setRunnerRows] = useState(runners)
  const [runnerId, setRunnerId] = useState('')
  const runner = runnerRows.find((item) => item.id === runnerId) ?? runnerRows.find((item) => item.name === 'This computer') ?? runnerRows[0]
  const [agentSettings, setAgentSettings] = useState<Record<string, boolean>>({ opencode: true })
  const [agentBusy, setAgentBusy] = useState(false)
  const [refreshingAgents, setRefreshingAgents] = useState(false)
  const [addAgentOpen, setAddAgentOpen] = useState(false)
  const [settings, setSettings] = useState<{ data_dir: string; auto_discover_agents: boolean; ssh_hosts: { name: string; options: Record<string, string> }[]; wandb_api_key_set: boolean; wandb_api_key_source: 'environment' | 'studio' | 'netrc' | null }>()
  const [destination, setDestination] = useState('')
  const [checkedDestination, setCheckedDestination] = useState('')
  const [key, setKey] = useState('')
  const [message, setMessage] = useState('')
  useEffect(() => { setRunnerRows(runners) }, [runners])
  useEffect(() => { if (!runnerId && runnerRows[0]) setRunnerId(runnerRows[0].id) }, [runnerId, runnerRows])
  useEffect(() => {
    setAgentSettings(runner?.enabled_agents ?? { opencode: true })
  }, [runner?.id])
  useEffect(() => { void api<typeof settings>('/api/v1/settings').then(setSettings).catch((error) => setMessage(String(error))) }, [])
  const availableAgents = Object.entries(runner?.agents ?? {}).filter(
    ([name, status]) => name !== 'opencode' && status !== 'unavailable',
  )
  async function saveAgentSettings(next: Record<string, boolean>) {
    if (!runner) return
    setAgentBusy(true)
    try {
      await api(`/api/v1/projects/${projectId}/runtime/agents`, { method: 'PUT', body: JSON.stringify({ agents: next }) })
      setAgentSettings(next)
      setMessage('Agent settings saved.')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not update agent settings')
    } finally { setAgentBusy(false) }
  }
  async function saveAgentDiscovery(enabled: boolean) {
    setAgentBusy(true)
    try {
      await api('/api/v1/settings', { method: 'PUT', body: JSON.stringify({ auto_discover_agents: enabled }) })
      setSettings((current) => current ? { ...current, auto_discover_agents: enabled } : current)
      setMessage('Agent discovery setting saved.')
      return true
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not update agent discovery')
      return false
    } finally { setAgentBusy(false) }
  }
  async function refreshAgents() {
    setRefreshingAgents(true)
    try {
      setRunnerRows([await api<LocalRuntime>(`/api/v1/projects/${projectId}/runtime`)])
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not refresh agents')
    } finally { setRefreshingAgents(false) }
  }
  async function enableAgentDiscovery() {
    if (!settings?.auto_discover_agents) {
      if (!await saveAgentDiscovery(true)) return
      setMessage('Autodiscovery enabled. Newly detected agents will appear after the runner refreshes.')
    } else {
      setMessage('Install or configure an ACP agent on this computer; discovered agents will appear after the runner refreshes.')
    }
    setAddAgentOpen(false)
  }
  async function checkDestination() {
    setMessage(''); setCheckedDestination('')
    try {
      const result = await api<{ data_dir: string }>('/api/v1/settings', { method: 'PUT', body: JSON.stringify({ check_data_dir: destination }) })
      setCheckedDestination(result.data_dir)
      setMessage(`Location is ready: ${result.data_dir}`)
    } catch (error) { setMessage(String(error)) }
  }
  async function moveData() {
    setMessage('')
    try {
      const result = await api<{ data_dir: string; restart_required: string }>('/api/v1/settings', { method: 'PUT', body: JSON.stringify({ data_dir: checkedDestination }) })
      setMessage(`Data moved to ${result.data_dir}. Restart Studio to use it.`)
      setSettings((current) => current ? { ...current, data_dir: result.data_dir } : current)
      setCheckedDestination('')
    } catch (error) { setMessage(String(error)); setCheckedDestination('') }
  }
  async function saveKey(event: React.FormEvent) {
    event.preventDefault(); setMessage('')
    try {
      await api('/api/v1/settings', { method: 'PUT', body: JSON.stringify({ wandb_api_key: key }) })
      setKey(''); setSettings((current) => current ? { ...current, wandb_api_key_set: Boolean(key.trim()), wandb_api_key_source: key.trim() ? 'studio' : null } : current); setMessage('W&B API key saved globally.')
    } catch (error) { setMessage(String(error)) }
  }
  return <div className="settings-page"><PageHeading eyebrow="STUDIO" title="Settings" description="Manage local data and environment settings." />
    <Tabs defaultValue="agents" className="settings-tabs"><TabsList aria-label="Settings sections"><TabsTrigger value="agents"><Bot size={15} /> Agents</TabsTrigger><TabsTrigger value="data"><Database size={15} /> Data</TabsTrigger><TabsTrigger value="ssh"><Server size={15} /> SSH hosts</TabsTrigger><TabsTrigger value="environment"><KeyRound size={15} /> Environment</TabsTrigger></TabsList>
    <TabsContent value="agents"><div className="agent-settings-page">
      <div className="agent-settings-context"><span>Configuring agents for</span><select aria-label="Choose computer" value={runner?.id ?? ''} onChange={(event) => setRunnerId(event.target.value)}>{runnerRows.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><span className={`agent-online-state ${runner?.online ? 'is-online' : ''}`}>{runner?.online ? 'Online' : 'Offline'}</span></div>
      <p className="agent-settings-description">Choose the agents Hiraku Studio can run on this computer and whether they are available in Chats.</p>
      <div className="agent-settings-toolbar">
        <Dialog open={addAgentOpen} onOpenChange={setAddAgentOpen}>
          <DialogTrigger asChild><Button variant="outline" size="sm"><Plus size={14} /> Add agent</Button></DialogTrigger>
          <DialogContent><DialogHeader><DialogTitle>Add an agent</DialogTitle><DialogDescription>Install an ACP-compatible agent on this computer, or configure a custom command with HIRAKU_STUDIO_&lt;NAME&gt;_ACP_COMMAND. With autodiscovery enabled, it will appear here after the runner refreshes.</DialogDescription></DialogHeader><DialogFooter><Button variant="outline" onClick={() => setAddAgentOpen(false)}>Close</Button><Button onClick={() => void enableAgentDiscovery()}>{settings?.auto_discover_agents ? 'Done' : 'Enable autodiscovery'}</Button></DialogFooter></DialogContent>
        </Dialog>
        <Button variant="outline" size="sm" disabled={!runner || refreshingAgents} onClick={() => void refreshAgents()}><RefreshCw size={14} className={refreshingAgents ? 'spin' : ''} /> Refresh</Button>
      </div>
      <div className="agent-settings-list">
        <AgentSettingsRow icon={<Sparkles size={16} />} title="OpenCode" description="Model and mode options come from ACP when a session starts." enabled={agentSettings.opencode ?? runner?.enabled_agents?.opencode ?? true} disabled={agentBusy || !runner} onToggle={(enabled) => void saveAgentSettings({ ...agentSettings, opencode: enabled })} />
        {availableAgents.map(([name]) => {
          const enabled = agentSettings[name] ?? false
          const label = name === 'codex' ? 'OpenAI Codex' : agentName(name)
          const launchable = runner?.agents[name] === 'launchable'
          return <AgentSettingsRow key={name} icon={modelIcon(name, label)} title={label} description={launchable ? 'Downloads and runs the ACP adapter when started' : enabled ? 'Enabled for new chats' : 'Off'} enabled={enabled} disabled={agentBusy || !runner} onToggle={(next) => {
            if (next && launchable && !window.confirm(`Enable ${label}? Hiraku will download and run its ACP adapter when you start a session.`)) return
            void saveAgentSettings({ ...agentSettings, [name]: next })
          }} />
        })}
        {!availableAgents.length && <p className="agent-settings-empty">No ACP agents detected on this computer yet.</p>}
        <AgentSettingsRow icon={<Search size={16} />} title="Show custom agents" description="Include agents configured with HIRAKU_STUDIO_<NAME>_ACP_COMMAND. Supported agents remain available regardless." enabled={settings?.auto_discover_agents ?? true} disabled={agentBusy || !settings} onToggle={(enabled) => void saveAgentDiscovery(enabled)} />
      </div>
    </div></TabsContent>
    <TabsContent value="data"><h2>Data directory</h2><Card className="settings-card"><CardHeader><CardTitle>Current location</CardTitle><CardDescription>{settings?.data_dir ?? 'Loading…'}</CardDescription></CardHeader><CardContent><div className="dialog-form"><Label htmlFor="data-dir">New location</Label><Input id="data-dir" value={destination} onChange={(event) => { setDestination(event.target.value); setCheckedDestination('') }} placeholder="/path/to/hiraku-data" /><div className="settings-actions"><Button type="button" variant="outline" disabled={!destination.trim()} onClick={() => void checkDestination()}>Check location</Button>{checkedDestination === destination && <Button type="button" onClick={() => void moveData()}>Move data here</Button>}</div></div></CardContent></Card></TabsContent>
    <TabsContent value="ssh"><h2>SSH hosts</h2><Card className="settings-card"><CardHeader><CardTitle>Configured hosts</CardTitle><CardDescription>Read from ~/.ssh/config on this computer. Select a host to inspect its options.</CardDescription></CardHeader><CardContent className="ssh-host-list">{settings?.ssh_hosts.length ? settings.ssh_hosts.map(({ name, options }) => <details key={name}><summary>{name}</summary><dl>{Object.entries(options).map(([option, value]) => <div key={option}><dt>{option}</dt><dd>{value}</dd></div>)}</dl></details>) : 'No named hosts found.'}</CardContent></Card></TabsContent>
    <TabsContent value="environment"><h2>Environment</h2><Card className="settings-card"><CardHeader><CardTitle>Weights & Biases</CardTitle><CardDescription>{settings?.wandb_api_key_source === 'environment' ? 'Using WANDB_API_KEY from the Studio process environment.' : settings?.wandb_api_key_source === 'studio' ? 'Using the API key saved in Studio settings (owner-only file permissions).' : settings?.wandb_api_key_source === 'netrc' ? 'Using the password for api.wandb.ai in ~/.netrc.' : 'No key is configured. Add one here, set WANDB_API_KEY in the environment, or add api.wandb.ai to ~/.netrc.'}</CardDescription></CardHeader><CardContent><form className="dialog-form" onSubmit={saveKey}><Label htmlFor="wandb-key">WANDB_API_KEY</Label><Input id="wandb-key" type="password" autoComplete="new-password" value={key} onChange={(event) => setKey(event.target.value)} placeholder="Enter a new key" /><Button disabled={!key.trim()}>Save key</Button></form></CardContent></Card></TabsContent></Tabs>
    {message && <p role="status">{message}</p>}
  </div>
}

function AgentSettingsRow({ icon, title, description, enabled, disabled, onToggle }: {
  icon: React.ReactNode; title: string; description: string; enabled: boolean; disabled: boolean
  onToggle: (enabled: boolean) => void
}) {
  return <div className="agent-settings-row">
    <span className="agent-settings-icon" aria-hidden="true">{icon}</span>
    <span className="agent-settings-copy"><strong>{title}</strong><small>{description}</small></span>
    <button className={`agent-settings-switch ${enabled ? 'is-enabled' : ''}`} type="button" role="switch" aria-label={`Enable ${title}`} aria-checked={enabled} disabled={disabled} onClick={() => onToggle(!enabled)}><span /></button>
  </div>
}

function ProjectDirectory({ projects, onOpen, onCreate }: { projects: Project[]; onOpen: (id: string) => void; onCreate: () => void }) {
  const [query, setQuery] = useState('')
  const visible = projects.filter((project) => `${project.name} ${project.path}`.toLowerCase().includes(query.toLowerCase()))
  return <section className="project-directory">
    <header><div><h1>Your projects</h1><p>Spaces where your team and agents think, share and work together.</p></div><Button onClick={onCreate}><Plus size={15} /> New project</Button></header>
    <label className="project-directory-search"><Search size={15} /><Input aria-label="Search your projects" placeholder="Search your projects" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
    {visible.length ? <div className="project-directory-grid">{visible.map((project) => <button className="project-directory-card" key={project.id} onClick={() => onOpen(project.id)}><strong>{project.name}</strong><span>Local Hiraku project</span><small>Local</small></button>)}</div> : <p className="project-directory-empty">{projects.length ? 'No projects match your search.' : 'No projects yet. Create one to get started.'}</p>}
  </section>
}

function Overview({ project, records, jobs, chats, runners, setSection, onRecord, onRefresh }: {
  project: Project; records: RecordItem[]; jobs: Job[]; chats: ResearchChat[]; runners: LocalRuntime[]
  setSection: (section: Section) => void; onRecord: (record: RecordItem) => void; onRefresh: () => void
}) {
  const recentRecords = [...records].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 5)
  const recentJobs = [...jobs].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 4)
  const jobStates = [...new Set(jobs.map((job) => job.state.toLowerCase()))]
    .map((state) => ({ state, count: jobs.filter((job) => job.state.toLowerCase() === state).length }))
  return <>
    <PageHeading eyebrow="PROJECT OVERVIEW" title="Overview" description={`${project.name} · Local project · created ${new Date(project.created_at).toLocaleDateString()}`} action={<Button variant="outline" onClick={onRefresh}><Activity size={15} /> Refresh</Button>} />
    <div className="stats-grid">
      <StatCard label="Research records" value={records.length} detail="Ideas, methods & findings" icon={BookOpen} tone="mint" />
      <StatCard label="Experiments running" value={jobs.filter((job) => ['active', 'running', 'dispatched'].includes(job.state.toLowerCase())).length} detail={`${jobs.length} total submissions`} icon={FlaskConical} tone="blue" />
      <StatCard label="Completed jobs" value={jobs.filter((job) => job.state.toLowerCase() === 'completed').length} detail="From this project" icon={Check} tone="lavender" />
      <StatCard label="Local compute" value={runners.length} detail={`${runners.filter((runner) => runner.online).length} active`} icon={Network} tone="peach" />
    </div>
    <Group className="overview-grid overview-resizable" orientation="horizontal" defaultLayout={{ records: 60, activity: 40 }}>
      <Panel id="records" minSize="35%"><Card className="panel-card recent-panel"><CardHeader className="panel-heading"><div><CardTitle>Research records</CardTitle><CardDescription>All records in this project</CardDescription></div><Button variant="ghost" size="sm" onClick={() => setSection('Records')}>Open records <ArrowUpRight size={13} /></Button></CardHeader><CardContent className="panel-content">
        {recentRecords.length ? <div className="record-list">{recentRecords.map((record, index) => <button className="record-row" key={record.id} onClick={() => onRecord(record)}><div className={`record-glyph glyph-${index % 4}`}>{record.type.slice(0, 1).toUpperCase()}</div><div className="record-row-main"><strong>{record.title || record.id}</strong><span>{record.id} <i>·</i> {record.type}</span></div><StatusPill state={record.status} /><span className="row-time">{timeAgo(record.updated_at)}</span><ChevronRight size={14} /></button>)}</div> : <EmptyInline icon={BookOpen} title="No research records yet" copy="Records give findings and experiments a shared context." action="Browse records" onClick={() => setSection('Records')} />}
      </CardContent></Card></Panel>
      <ResizeHandle className="overview-resize-handle" aria-label="Resize overview panels" />
      <Panel id="activity" minSize="30%"><Card className="panel-card activity-panel"><CardHeader className="panel-heading"><div><CardTitle>Recent activity</CardTitle><CardDescription>What's happening in the project</CardDescription></div><Activity size={16} className="heading-icon" /></CardHeader><CardContent className="panel-content">
        {!!jobStates.length && <div className="job-state-chart" role="img" aria-label="Jobs by status"><ResponsiveContainer width="100%" height={130}><BarChart data={jobStates} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border-subtle)" /><XAxis dataKey="state" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: 'var(--text-muted)' }} /><YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: 'var(--text-muted)' }} /><ChartTooltip /><Bar dataKey="count" name="Jobs" fill="var(--state-running)" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></div>}
        {recentJobs.length ? <div className="activity-list">{recentJobs.map((job) => <div key={job.id} className="activity-row"><div className="activity-icon"><TerminalSquare size={15} /></div><div className="activity-main"><strong>{job.command.join(' ')}</strong><span>{job.record_id || 'Unattributed'} · {job.executor}</span></div><StatusPill state={job.state} /><span className="row-time">{timeAgo(job.updated_at)}</span></div>)}</div> : <EmptyInline icon={Activity} title="No experiments yet" copy="Run a command through this computer's available executors." action="Explore jobs" onClick={() => setSection('Jobs')} />}
      </CardContent></Card></Panel>
    </Group>
    <div className="lower-grid">
      <Card className="panel-card focus-card"><CardHeader className="panel-heading"><div><CardTitle>Project activity</CardTitle><CardDescription>Local records and experiment history</CardDescription></div></CardHeader><CardContent className="activity-summary"><div><span>Records</span><strong>{records.length.toLocaleString()}</strong></div><div><span>Experiment jobs</span><strong>{jobs.length.toLocaleString()}</strong></div><div><span>Active jobs</span><strong>{jobs.filter((job) => ['queued', 'dispatched', 'active', 'running'].includes(job.state.toLowerCase())).length.toLocaleString()}</strong></div></CardContent></Card>
      <Card className="panel-card agent-card"><CardHeader className="panel-heading"><div><CardTitle>Agent sessions</CardTitle><CardDescription>Local research conversations</CardDescription></div><Sparkles size={16} className="heading-icon" /></CardHeader><CardContent className="agent-card-body">{chats.length ? chats.slice(0, 2).map((chat) => <div className="session-mini" key={chat.id}><Avatar className="agent-avatar"><AvatarFallback>{chat.title.slice(0, 1).toUpperCase()}</AvatarFallback></Avatar><div><strong>{chat.title}</strong><span>{timeAgo(chat.updated_at)}</span></div><span className="nav-count">{chat.sessions.length}</span></div>) : <div className="agent-empty"><div className="agent-orbit"><Sparkles size={17} /></div><p>No sessions yet</p><span>Start a research conversation.<br />Your chat stays local.</span></div>}<div className="agent-card-footer"><span><ShieldCheck size={13} /> Local session history</span><Button variant="outline" size="sm" onClick={() => setSection('Chats')}>New session</Button></div></CardContent></Card>
    </div>
  </>
}

function StatCard({ label, value, detail, icon: Icon, tone }: { label: string; value: number; detail: string; icon: typeof Atom; tone: string }) {
  return <Card className="stat-card"><CardContent><div className={`stat-icon ${tone}`}><Icon size={17} /></div><div className="stat-number">{value.toLocaleString()}</div><div className="stat-label">{label}</div><div className="stat-detail">{detail}</div></CardContent></Card>
}

function EmptyInline({ icon: Icon, title, copy, action, onClick }: { icon: typeof Atom; title: string; copy: string; action: string; onClick: () => void }) {
  return <div className="empty-inline"><div><Icon size={18} /></div><strong>{title}</strong><p>{copy}</p><Button variant="outline" size="sm" onClick={onClick}>{action} <ArrowUpRight size={13} /></Button></div>
}

function RecordsPage({ records, search, setSearch, onRecord }: { records: RecordItem[]; search: string; setSearch: (value: string) => void; onRecord: (record: RecordItem) => void }) {
  const [filter, setFilter] = useState('all')
  const [sort, setSort] = useState('updated-desc')
  const filtered = filter === 'all' ? records : records.filter((record) => record.type.toLowerCase() === filter)
  const shown = [...filtered].sort((left, right) => {
    const comparison = sort.startsWith('updated')
      ? left.updated_at.localeCompare(right.updated_at)
      : (left.title || left.id).localeCompare(right.title || right.id)
    return sort.endsWith('asc') ? comparison : -comparison
  })
  const types = [...new Set(records.map((record) => record.type.toLowerCase()))]
  return <><PageHeading eyebrow="SCIENTIFIC MEMORY" title="Research records" description="Ideas, methods, decisions, and findings that carry your work forward." />
    <div className="record-browser">
      <div className="record-browser-tools"><div className="search-field"><Search size={15} /><Input aria-label="Search records" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search records…" /></div><label className="sr-only" htmlFor="record-type">Filter by record type</label><select id="record-type" className="toolbar-select" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All types ({records.length})</option>{types.map((type) => <option key={type} value={type}>{type}</option>)}</select><label className="sr-only" htmlFor="record-sort">Sort records</label><select id="record-sort" className="toolbar-select" value={sort} onChange={(event) => setSort(event.target.value)}><option value="updated-desc">Recently updated</option><option value="updated-asc">Oldest updated</option><option value="title-asc">Title A–Z</option><option value="title-desc">Title Z–A</option></select><span className="record-count">{shown.length} {shown.length === 1 ? 'record' : 'records'}</span></div>
      {shown.length ? <div className="table-wrap"><table className="studio-table record-table"><thead><tr><th scope="col">Record</th><th scope="col">Type</th><th scope="col">Status</th><th scope="col">Updated</th></tr></thead><tbody>{shown.map((record) => <tr key={record.id}><td><button className="record-table-open" onClick={() => onRecord(record)}><strong>{record.title || record.id}</strong><span>{record.id}</span>{record.description && <small>{record.description}</small>}</button></td><td><span className="type-chip">{record.type}</span></td><td><StatusPill state={record.status} /></td><td><time dateTime={record.updated_at} title={new Date(record.updated_at).toLocaleString()}>{new Date(record.updated_at).toLocaleDateString()}</time></td></tr>)}</tbody></table></div> : <div className="record-empty"><BookOpen size={18} /><strong>{records.length ? 'No matching records' : 'No research records yet'}</strong><span>{records.length ? 'Try another search or record type.' : 'Create a record with Hiraku CLI or MCP and it will appear here.'}</span></div>}
    </div>
  </>
}

function ChatActions({ projectId, chat, onDeleted }: { projectId: string; chat: ResearchChat; onDeleted: () => void }) {
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [deleting, setDeleting] = useState(false)
  async function remove() {
    setDeleting(true); setError('')
    try {
      const path = `/api/v1/projects/${projectId}/sessions/${chat.id}`
      const deadline = Date.now() + 120_000
      while (true) {
        const result = await api<{ status: string } | undefined>(path, { method: 'DELETE' })
        if (result?.status !== 'stopping') break
        if (Date.now() >= deadline) throw new Error('The agent is still stopping. Try deleting again in a moment.')
        await new Promise((resolve) => window.setTimeout(resolve, 1000))
      }
      setOpen(false); onDeleted()
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Could not delete chat')
    } finally { setDeleting(false) }
  }
  return <>
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button variant="ghost" size="icon" className="session-nav-more" aria-label={`Options for ${chat.title}`} title={`Options for ${chat.title}`}><MoreHorizontal size={15} /></Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" side="right">
        <DropdownMenuItem className="text-destructive focus:text-destructive" onSelect={() => setOpen(true)}>
          <Trash2 size={14} /> Delete chat
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
    <Dialog open={open} onOpenChange={setOpen}>
    <DialogContent><DialogHeader><DialogTitle>Delete “{chat.title}”?</DialogTitle><DialogDescription>This permanently deletes the chat, its messages, and its agent session history. Active agents are stopped first. Worktree files remain in the local project.</DialogDescription></DialogHeader>{error && <p className="form-error" role="alert">{error}</p>}<DialogFooter><Button variant="outline" disabled={deleting} onClick={() => setOpen(false)}>Keep chat</Button><Button variant="destructive" disabled={deleting} onClick={() => void remove()}><Trash2 size={14} />{deleting ? 'Stopping and deleting…' : 'Delete chat'}</Button></DialogFooter></DialogContent>
    </Dialog>
  </>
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

function SessionChat({ projectId, session, onRetry }: { projectId: string; session: Session; chatId?: string; onRetry?: () => Promise<void> }) {
  const nativeInspectorTarget = useContext(SessionInspectorContext)
  const navigate = useNavigate()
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
  const [nativeSessionId, setNativeSessionId] = useState(session.native_session_id)
  const attachmentAdapter = useMemo(createStudioAttachmentAdapter, [])
  const lastEventId = useRef(0)
  const pendingPromptIds = useRef(new Set<string>())
  const replyStartedAt = useRef(new Map<string, Date>())
  const base = `/api/v1/projects/${projectId}/sessions/${session.id}`
  const chatBase = base

  useEffect(() => {
    if (session.native_session_id) setNativeSessionId(session.native_session_id)
  }, [session.native_session_id])

  useEffect(() => {
    let active = true
    let polling = false
    let stream: EventSource | undefined
    const poll = async () => {
      if (!active || polling) return
      polling = true
      try {
        const messages = await api<StoredChatMessage[]>(`${chatBase}/messages`)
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
        if (event.payload.client_id && event.kind !== 'prompt' && !replyStartedAt.current.has(event.payload.client_id)) {
          replyStartedAt.current.set(event.payload.client_id, new Date())
        }
        setEvents((current) => [...current, event])
        if (event.kind === 'prompt' && event.payload.client_id) {
          pendingPromptIds.current.add(event.payload.client_id)
          setIsRunning(true)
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
      lastEventId.current = history.at(-1)?.id ?? 0
      const pending = new Set<string>()
      for (const event of history) {
        const clientId = event.payload.client_id
        if (!clientId) continue
        if (event.kind === 'prompt') {
          pending.add(clientId)
          if (event.created_at) replyStartedAt.current.set(clientId, new Date(event.created_at))
        } else if (['prompt_complete', 'error'].includes(event.kind)) {
          pending.delete(clientId)
        }
      }
      const generating = session.is_generating ?? pending.size > 0
      pendingPromptIds.current = generating ? pending : new Set()
      setEvents(history)
      setIsRunning(generating)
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
  }, [base, chatBase, session.id, session.is_generating, session.parent_session_id, session.status])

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
      const saved = await api<{ id: string }>(`${chatBase}/prompt`, { method: 'POST', body: JSON.stringify({ text, attachments: promptAttachments, client_id: clientId }) })
      setOptimistic((current) => current.map((item) => item.id === clientId ? { ...item, id: saved.id } : item))
    } catch (problem) {
      pendingPromptIds.current.delete(clientId)
      setIsRunning(pendingPromptIds.current.size > 0)
      setError(problem instanceof Error ? problem.message : 'Could not send prompt')
    }
  }, [chatBase, session.id])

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
    let currentClientId: string | undefined
    const attachmentsByMessageId = new Map(events
      .filter((event) => event.kind === 'prompt' && event.payload.message_id)
      .map((event) => [event.payload.message_id!, fromPromptAttachments(event.payload.attachments)]))
    const persisted = storedMessages.map((message) => {
      if (message.role === 'user') {
        currentClientId = message.client_id ?? clientByUserMessage.get(message.id)
        return { id: message.id, role: message.role, content: message.content, attachments: attachmentsByMessageId.get(message.id) ?? [], createdAt: new Date(message.created_at) }
      }
      const clientId = message.client_id ?? currentClientId
      currentClientId = undefined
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
        createdAt: replyStartedAt.current.get(id) ?? createdAtByClientId.get(id) ?? new Date(),
      }] : []
    })
    return [...persisted, ...optimistic.filter((message) => !storedIds.has(message.id)), ...pending]
  }, [acpReplies, events, isRunning, optimistic, storedMessages])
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

function JobsPage({ jobs, runners, projectId, records, refresh }: { jobs: Job[]; runners: LocalRuntime[]; projectId: string; records: RecordItem[]; refresh: () => void }) {
  const [search, setSearch] = useState('')
  const [state, setState] = useState('all')
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null)
  const selectedJob = jobs.find((job) => job.id === selectedJobId)
  const states = [...new Set(jobs.map((job) => job.state.toLowerCase()))].sort()
  const shown = jobs.filter((job) => (state === 'all' || job.state.toLowerCase() === state) && `${job.id} ${job.command.join(' ')} ${job.record_id ?? ''} ${job.executor}`.toLowerCase().includes(search.trim().toLowerCase()))
  const columns: ColumnDef<Job>[] = [
    { id: 'command', header: 'Job', cell: ({ row }) => <div className="command-cell"><TerminalSquare size={15} /><code title={row.original.command.join(' ')}>{row.original.command.join(' ')}</code><span>{row.original.id.slice(0, 8)}</span></div> },
    { id: 'record', header: 'Record', cell: ({ row }) => row.original.record_id ? <span className="type-chip">{records.find((record) => record.id === row.original.record_id)?.title ?? row.original.record_id}</span> : <span className="muted-copy">Unattributed</span> },
    { id: 'executor', header: 'Executor', cell: ({ row }) => <span>{row.original.executor}</span> },
    { id: 'status', header: 'Status', cell: ({ row }) => <StatusPill state={row.original.state} /> },
    { id: 'updated', header: 'Updated', cell: ({ row }) => <time className="table-time" dateTime={row.original.updated_at}>{timeAgo(row.original.updated_at)}</time> },
    { id: 'duration', header: 'Duration', cell: () => <span className="muted-copy" title="Duration is not provided by the Studio API">Unavailable</span> },
    { id: 'details', header: '', cell: ({ row }) => <Button variant="ghost" size="sm" onClick={() => setSelectedJobId(row.original.id)} aria-label={`Open details for ${row.original.command.join(' ')}`}>Details</Button> },
  ]
  const count = (matches: string[]) => jobs.filter((job) => matches.includes(job.state.toLowerCase())).length
  return <><PageHeading title="Jobs" description="Submit and monitor scientific work from this project." action={<JobDialog projectId={projectId} runtime={runners[0] ?? null} records={records} onCreated={refresh} />} />
    <div className="jobs-summary" aria-label="Job counts">{[
      ['Total', jobs.length, ''], ['Queued', count(['queued', 'dispatched']), 'pending'], ['Running', count(['starting', 'active', 'running']), 'running'], ['Completed', count(['completed']), 'completed'], ['Failed', count(['failed']), 'failed'],
    ].map(([label, value, tone]) => <div className={tone ? `job-stat ${tone}` : 'job-stat'} key={label as string}><span className="summary-number">{value}</span><span>{label}</span></div>)}</div>
    <div className="jobs-layout"><section className="jobs-table" aria-label="Project jobs"><div className="jobs-toolbar"><div className="search-field"><Search size={15} /><Input aria-label="Search jobs" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search jobs, records, IDs…" /></div><select aria-label="Filter jobs by status" className="toolbar-select" value={state} onChange={(event) => setState(event.target.value)}><option value="all">All statuses</option>{states.map((item) => <option key={item} value={item}>{item.replaceAll('_', ' ')}</option>)}</select><Button variant="outline" size="sm" onClick={refresh} title="Refresh jobs"><Activity size={14} /> Refresh</Button></div>{shown.length ? <DataTable columns={columns} data={shown} /> : <div className="table-empty"><TerminalSquare size={18} /><strong>{jobs.length ? 'No matching jobs' : 'No jobs yet'}</strong><span>{jobs.length ? 'Try another search or status.' : 'Submit a command to run it with an available executor.'}</span>{!jobs.length && <JobDialog projectId={projectId} runtime={runners[0] ?? null} records={records} onCreated={refresh} />}</div>}</section>
    {selectedJob && <aside className="job-detail" aria-label="Job details"><header><div><span>JOB DETAILS</span><button className="job-detail-close" aria-label="Close job details" onClick={() => setSelectedJobId(null)}><X size={16} /></button></div><h2>{selectedJob.command.join(' ')}</h2><StatusPill state={selectedJob.state} /></header><dl><div><dt>Record</dt><dd>{records.find((record) => record.id === selectedJob.record_id)?.title ?? selectedJob.record_id ?? 'Unattributed'}</dd></div><div><dt>Executor</dt><dd>{selectedJob.executor}</dd></div><div><dt>Compute host</dt><dd>This computer</dd></div><div><dt>Updated</dt><dd><time dateTime={selectedJob.updated_at}>{new Date(selectedJob.updated_at).toLocaleString()}</time></dd></div><div><dt>Duration</dt><dd>Unavailable</dd></div></dl>{selectedJob.result?.error && <p className="form-error" role="alert">{selectedJob.result.error}</p>}{(['stdout', 'stderr'] as const).map((stream) => <section className="job-log-stream" key={stream}><h3>{stream}</h3><pre>{selectedJob.result?.logs?.[stream] || 'No output available yet.'}</pre></section>)}</aside>}</div>
  </>
}

function LeaderboardsPage({ projectId }: { projectId: string }) {
  const [leaderboards, setLeaderboards] = useState<LeaderboardInfo[]>([])
  const [selected, setSelected] = useState('')
  const [runs, setRuns] = useState<LeaderboardRun[]>([])
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [loaded, setLoaded] = useState(false)
  const [runsLoaded, setRunsLoaded] = useState(false)
  const [sort, setSort] = useState<{ key: string; descending: boolean }>({ key: 'timestamp', descending: true })
  const [chartMetric, setChartMetric] = useState('')
  const [showDetails, setShowDetails] = useState(false)
  const [showAllRuns, setShowAllRuns] = useState(false)
  const names = leaderboards.map((item) => item.name)
  const leaderboard = leaderboards.find((item) => item.name === selected)
  const discoveredMetrics = [...new Set(runs.flatMap((run) => Object.keys(run.metrics ?? {})))]
  const metricColumns = [...new Set([...(leaderboard?.metrics?.map((metric) => metric.name) ?? []), ...discoveredMetrics])]
  const selectedChartMetric = metricColumns.includes(chartMetric) ? chartMetric : metricColumns[0] ?? ''
  const chartRuns = [...runs]
    .filter((run) => typeof run.metrics?.[selectedChartMetric] === 'number')
    .sort((a, b) => String(a.timestamp ?? '').localeCompare(String(b.timestamp ?? '')))
    .map((run, index) => ({ ...run, chartNumber: index + 1, chartValue: run.metrics?.[selectedChartMetric] as number }))
  const valueFor = (run: Record<string, unknown>, key: string) => key.startsWith('metric:')
    ? ((run.metrics as Record<string, unknown> | undefined)?.[key.slice(7)])
    : run[key]
  const formatMetric = (value: unknown) => typeof value === 'number'
    ? new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 }).format(value)
    : String(value ?? '—')
  const formatTimestamp = (value: unknown) => {
    if (typeof value !== 'string') return '—'
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(date)
  }
  const sortedRuns = sort.key ? [...runs].sort((a, b) => {
    const left = valueFor(a, sort.key) ?? ''
    const right = valueFor(b, sort.key) ?? ''
    const result = typeof left === 'number' && typeof right === 'number'
      ? left - right
      : String(left).localeCompare(String(right), undefined, { numeric: true, sensitivity: 'base' })
    return sort.descending ? -result : result
  }) : runs
  const tableRuns = showAllRuns ? sortedRuns : sortedRuns.slice(0, 10)
  const sortHeader = (key: string, label: string, descendingByDefault = false) => <th key={key} scope="col" aria-sort={sort.key === key ? sort.descending ? 'descending' : 'ascending' : 'none'}><button className="sort-header" onClick={() => setSort((current) => ({ key, descending: current.key === key ? !current.descending : descendingByDefault }))}>{label}<ArrowUpDown size={12} /></button></th>
  useEffect(() => {
    let active = true
    setLoaded(false)
    void api<LeaderboardInfo[]>(`/api/v1/projects/${projectId}/leaderboards`).then((found) => {
      if (!active) return
      setLeaderboards(found)
      setSelected((current) => found.some((item) => item.name === current) ? current : found[0]?.name ?? '')
      setLoaded(true)
    }).catch((issue) => { if (active) { setError(issue instanceof Error ? issue.message : 'Could not load leaderboards'); setLoaded(true) } })
    return () => { active = false }
  }, [projectId, retry])
  useEffect(() => {
    if (!selected) { setRuns([]); setRunsLoaded(true); return }
    let active = true
    setRunsLoaded(false)
    void api<LeaderboardRun[]>(`/api/v1/projects/${projectId}/leaderboards/${encodeURIComponent(selected)}/runs`).then((result) => { if (active) { setRuns(result); setRunsLoaded(true) } }).catch((issue) => { if (active) { setError(issue instanceof Error ? issue.message : 'Could not load runs'); setRunsLoaded(true) } })
    return () => { active = false }
  }, [projectId, selected, retry])
  return <><PageHeading eyebrow="TRACKING & COMPARISON" title="Leaderboards" description="Compare experiment runs from this project's configured tracking sources." action={<Button variant="outline" onClick={() => { setError(''); setRetry((value) => value + 1) }}><Activity size={14} /> Refresh</Button>} />
    {error && <div className="inline-error" role="alert"><span>{error}</span><Button variant="outline" size="sm" onClick={() => { setError(''); setLoaded(false); setRunsLoaded(false); setSelected(''); setRetry((value) => value + 1) }}>Retry</Button></div>}
    {!loaded ? <div className="project-data-state"><LoaderCircle className="spin" size={18} /><span>Loading leaderboards…</span></div> : error ? null : names.length ? <Card className="data-card"><div className="data-toolbar"><div><h2 className="toolbar-title">{selected || 'Runs'}</h2><p className="toolbar-subtitle">{runs.length} normalized runs · {leaderboards.find((item) => item.name === selected)?.source_type}</p></div><select className="toolbar-select" aria-label="Choose leaderboard" value={selected} onChange={(event) => { setRunsLoaded(false); setRuns([]); setShowAllRuns(false); setError(''); setSelected(event.target.value) }}>{names.map((name) => <option key={name} value={name}>{name} · {leaderboards.find((item) => item.name === name)?.source_type}</option>)}</select></div>{!runsLoaded ? <div className="project-data-state"><LoaderCircle className="spin" size={18} /><span>Loading runs…</span></div> : runs.length ? <><div className="leaderboard-controls"><label>Metric trend <select className="toolbar-select" aria-label="Choose chart metric" value={selectedChartMetric} onChange={(event) => setChartMetric(event.target.value)}>{metricColumns.map((metric) => <option key={metric} value={metric}>{metric}</option>)}</select></label><Button variant="outline" size="sm" onClick={() => setShowDetails((shown) => !shown)}>{showDetails ? 'Hide details' : 'Show details'}</Button></div>{chartRuns.length > 0 && <Card className="leaderboard-chart"><div className="chart-heading"><strong>{selectedChartMetric}</strong><span>{chartRuns.length} runs</span></div><ResponsiveContainer width="100%" height={210}><LineChart data={chartRuns}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="chartNumber" type="number" domain={[1, "dataMax"]} tickCount={6} tickFormatter={(value) => `#${value}`} /><YAxis width={64} /><ChartTooltip labelFormatter={(value) => { const point = chartRuns.find((item) => item.chartNumber === Number(value)); return point ? `${formatTimestamp(point.timestamp)} · ${String(point.id).slice(0, 8)}` : `Run ${value}` }} formatter={(value) => formatMetric(value)} contentStyle={{ backgroundColor: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, color: "var(--popover-foreground)", padding: "10px 12px" }} labelStyle={{ color: "var(--popover-foreground)" }} itemStyle={{ color: "var(--popover-foreground)" }} wrapperStyle={{ outline: "none" }} /><Line type="monotone" dataKey="chartValue" stroke="var(--primary)" strokeWidth={2} dot={false} activeDot={{ r: 4 }} /></LineChart></ResponsiveContainer></Card>}<div className="data-toolbar run-table-heading"><div><h3>Recent runs</h3><p>{showAllRuns ? `Showing all ${runs.length} runs` : `Showing ${Math.min(10, runs.length)} of ${runs.length} runs`}</p></div><Button variant="outline" size="sm" onClick={() => setShowAllRuns((shown) => !shown)}>{showAllRuns ? "Show recent 10" : `Show all ${runs.length}`}</Button></div><div className="table-wrap"><table className="studio-table"><thead><tr>{sortHeader('id', 'Run')}{sortHeader('record_id', 'Record')}{showDetails && <th scope="col">Parameters</th>}{(showDetails ? metricColumns : selectedChartMetric ? [selectedChartMetric] : []).map((key) => sortHeader(`metric:${key}`, key, leaderboard?.metrics?.find((metric) => metric.name === key)?.direction === 'maximize'))}{showDetails && sortHeader('commit', 'Commit')}{sortHeader('timestamp', 'When', true)}</tr></thead><tbody>{tableRuns.map((run, index) => { const url = typeof run.url === 'string' && /^https?:\/\//i.test(run.url) ? run.url : null; const params = (run.params as Record<string, unknown> | undefined) ?? {}; const preview = Object.entries(params).slice(0, 3).map(([key, value]) => `${key}=${String(value)}`).join(', '); return <tr key={String(run.id ?? index)}><td>{url ? <a href={url} target="_blank" rel="noreferrer" title={String(run.id ?? '—')}>{String(run.id ?? '—').slice(0, 12)}…<ArrowUpRight size={12} /></a> : <strong title={String(run.id ?? '—')}>{String(run.id ?? '—').slice(0, 12)}…</strong>}</td><td>{String(run.record_id ?? '—')}</td>{showDetails && <td title={JSON.stringify(params)}>{preview || '—'}</td>}{(showDetails ? metricColumns : selectedChartMetric ? [selectedChartMetric] : []).map((key) => <td className="numeric-cell" key={key}>{formatMetric(((run.metrics as Record<string, unknown>) ?? {})[key])}</td>)}{showDetails && <td><code>{String(run.commit ?? '—').slice(0, 8)}</code></td>}<td title={String(run.timestamp ?? '—')}>{formatTimestamp(run.timestamp)}</td></tr> })}</tbody></table></div></> : <div className="table-empty"><Activity size={20} /><strong>No runs yet</strong><span>This source is configured. Runs are loaded directly from its configured local or provider source.</span></div>}</Card> : <Card className="empty-large leaderboard-empty"><div className="empty-icon"><Activity size={24} /></div><h2>No leaderboards configured</h2><p>Add a definition under <code>hiraku/leaderboards/</code>. Provider credentials are read from the local Studio API environment.</p><code>hiraku leaderboard create validation --source mlflow</code></Card>}
  </>
}

function ComputePage({ runners }: { runners: LocalRuntime[] }) {
  const local = runners[0]
  const executors = local?.capabilities.filter((capability) => !capability.startsWith('acp:')) ?? []
  const agents = local?.capabilities.filter((capability) => capability.startsWith('acp:')).map((capability) => capability.slice(4)) ?? []
  return <><PageHeading eyebrow="LOCAL EXECUTION" title="Compute" description="Jobs and agent sessions run from this Studio process using the selected project checkout." />
    <Card className="data-card runners-card"><div className="data-toolbar"><div><h2 className="toolbar-title">This computer</h2><p className="toolbar-subtitle">Local jobs run through PSI/J on this computer.</p></div><StatusPill state={local?.online ? 'online' : 'offline'} /></div><div className="runner-security"><Cpu size={14} /><span>PSI/J executors: {executors.map((name) => name === 'local-detached' ? 'local (detached)' : name).join(', ') || 'Discovering local executors'}</span></div><div className="runner-security"><Sparkles size={14} /><span>ACP agents: {agents.join(', ') || 'Install OpenCode or Bun and configure an agent provider'}</span></div></Card>
  </>
}

export default App
