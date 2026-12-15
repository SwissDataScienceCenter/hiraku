import type {
  AgentCapabilities,
  ContentBlock,
  InitializeResponse,
  LoadSessionResponse,
  NewSessionResponse,
  PromptRequest,
  PromptResponse,
  RequestPermissionRequest,
  SessionNotification,
  SessionUpdate,
  ToolCall,
} from '@agentclientprotocol/sdk'
import type {
  AcpAdapterConnectOptions,
  AcpClientAdapter,
  AcpClientConnection,
} from '@hafbit/react-acp/core'
import { api } from '../../lib/api.ts'
import type { Session, ChatPromptAttachment } from '@/types/studio'
import type { SessionEvent, SessionEventPayload } from './types'

type HirakuEvent = SessionEvent & { created_at?: string }
type AcpClientNotification = Parameters<AcpAdapterConnectOptions['handlers']['sessionUpdate']>[0]
type AcpClientPermissionRequest = Parameters<AcpAdapterConnectOptions['handlers']['requestPermission']>[0]
type PromptWaiter = { resolve: (response: PromptResponse) => void; reject: (error: Error) => void }
type AdapterOptions = {
  projectId: string
  agent: string
  workspace: string
  session?: Session
  onEvent?: (event: HirakuEvent, replay?: boolean) => void
  onRunState?: (isRunning: boolean) => void
  onError?: (error: unknown) => void
}

const stopReason = (payload: SessionEventPayload): PromptResponse['stopReason'] => {
  if (payload.outcome === 'cancelled' || payload.stop_reason === 'cancelled') return 'cancelled'
  if (payload.outcome === 'limit_exceeded' || payload.stop_reason === 'max_tokens' || payload.stop_reason === 'max_turn_requests') return 'max_turn_requests'
  if (payload.outcome === 'refused' || payload.stop_reason === 'refusal') return 'refusal'
  return 'end_turn'
}

function isNativeUpdate(event: HirakuEvent): boolean {
  return typeof event.payload.sessionUpdate === 'string' || Boolean(event.kind && [
    'agent_message_chunk', 'agent_thought_chunk', 'user_message_chunk', 'tool_call',
    'tool_call_update', 'plan', 'plan_update', 'current_mode_update',
    'config_option_update', 'available_commands_update', 'usage_update',
  ].includes(event.kind))
}

function notification(
  sessionId: string,
  event: HirakuEvent,
  assistantMessageId?: string,
): SessionNotification[] {
  if (event.kind === 'prompt') {
    const promptId = event.payload.client_id ?? `event-${event.id}`
    const content: ContentBlock[] = []
    if (event.payload.text) content.push({ type: 'text', text: event.payload.text })
    for (const attachment of event.payload.attachments ?? []) {
      for (const part of attachment.content) {
        if (part.type === 'text' && part.text) content.push({ type: 'text', text: part.text })
        else if (part.type === 'image' && part.mime_type && part.data) {
          content.push({ type: 'image', mimeType: part.mime_type, data: part.data })
        } else if (part.type === 'file' && part.mime_type === 'application/pdf' && part.data) {
          content.push({
            type: 'resource',
            resource: { uri: attachment.name, mimeType: part.mime_type, blob: part.data },
          })
        }
      }
    }
    return content.map((block, index) => ({
      sessionId,
      update: {
        sessionUpdate: 'user_message_chunk',
        messageId: event.payload.message_id ?? promptId,
        content: block,
      } as SessionUpdate,
      _meta: {
        hiraku: {
          eventId: event.id,
          clientId: promptId,
          createdAt: event.created_at,
          contentIndex: index,
          sentAt: event.created_at ? Date.parse(event.created_at) : undefined,
        },
      },
    } as SessionNotification))
  }
  if (event.kind === 'prompt_complete' || event.kind === 'error') {
    const outcome = event.kind === 'error' ? event.payload.outcome ?? 'failed' : event.payload.outcome ?? 'completed'
    const failed = outcome !== 'completed'
    const reason = stopReason(event.payload)
    const clientId = event.payload.client_id ?? `event-${event.id}`
    return [{
      sessionId,
      update: {
        sessionUpdate: 'agent_message_chunk',
        messageId: assistantMessageId ?? `hiraku-${clientId}`,
        content: { type: 'text', text: '' },
      } as SessionUpdate,
      _meta: {
        hiraku: {
          eventId: event.id,
          clientId: event.payload.client_id,
          createdAt: event.created_at,
          outcome,
          message: event.payload.message,
          stopReason: event.payload.stop_reason,
          messageState: {
            finishedAt: event.created_at ? Date.parse(event.created_at) : undefined,
            status: failed
              ? { type: 'incomplete', stopReason: reason, error: event.payload.message ?? `Turn ${outcome}` }
              : { type: 'complete', stopReason: reason },
          },
        },
      },
    } as SessionNotification]
  }
  if (event.kind === 'session_config_options') {
    const configOptions = event.payload.options ?? []
    return [{
      sessionId,
      update: { sessionUpdate: 'config_option_update', configOptions } as unknown as SessionUpdate,
      _meta: { hiraku: { eventId: event.id, createdAt: event.created_at } },
    } as SessionNotification]
  }
  if (!isNativeUpdate(event)) return []

  const { acp_session_id, client_id, ...nativeUpdate } = event.payload
  const update = {
    ...nativeUpdate,
    sessionUpdate: nativeUpdate.sessionUpdate ?? event.kind,
  } as unknown as SessionUpdate
  return [{
    sessionId,
    update,
    _meta: {
      hiraku: {
        eventId: event.id,
        ...(typeof acp_session_id === 'string' ? { nativeSessionId: acp_session_id } : {}),
        ...(typeof client_id === 'string' ? { clientId: client_id } : {}),
        createdAt: event.created_at,
      },
    },
  } as SessionNotification]
}

function attachments(content: ContentBlock[]): ChatPromptAttachment[] {
  const result: ChatPromptAttachment[] = []
  for (const [index, block] of content.entries()) {
    if (block.type === 'text') continue
    const value = block as unknown as Record<string, unknown>
    if (value.type === 'image' && typeof value.data === 'string' && typeof value.mimeType === 'string') {
      result.push({
        id: `acp-image-${index}`,
        name: `Image ${index + 1}`,
        type: 'image',
        content_type: value.mimeType,
        content: [{ type: 'image', data: value.data, mime_type: value.mimeType }],
      })
      continue
    }
    if (value.type === 'resource_link') {
      throw new Error('ACP resource links are not supported by the Studio attachment API')
    }
    if (value.type === 'resource' || value.type === 'embeddedResource') {
      const resource = (value.resource ?? value) as Record<string, unknown>
      if (typeof resource.text === 'string') {
        result.push({
          id: `acp-file-${index}`, name: 'Attached file', type: 'file',
          content_type: typeof resource.mimeType === 'string' ? resource.mimeType : undefined,
          content: [{ type: 'text', text: resource.text }],
        })
      } else if (typeof resource.blob === 'string' && typeof resource.mimeType === 'string') {
        result.push({
          id: `acp-file-${index}`, name: 'Attached file', type: 'file',
          content_type: resource.mimeType,
          content: [{ type: 'file', data: resource.blob, mime_type: resource.mimeType }],
        })
      }
    }
  }
  return result
}

export class HirakuAcpAdapter implements AcpClientAdapter {
  private readonly base: string
  private readonly options: AdapterOptions
  private readonly waiters = new Map<string, PromptWaiter>()
  private readonly seen = new Map<string, Set<number>>()
  private readonly activePrompts = new Map<string, string[]>()
  private readonly assistantMessageIds = new Map<string, string>()
  private readonly eventSources = new Map<string, EventSource>()
  private readonly cursors = new Map<string, number>()
  private activeSessionId?: string
  private readonly nativeSessionIds = new Map<string, string>()
  private handlers?: AcpAdapterConnectOptions['handlers']
  private signal?: AbortSignal
  private actualCapabilities?: AgentCapabilities

  constructor(options: AdapterOptions) {
    this.options = options
    this.base = `/api/v1/projects/${encodeURIComponent(options.projectId)}/sessions`
    if (options.session?.native_session_id) {
      this.nativeSessionIds.set(options.session.id, options.session.native_session_id)
    }
  }

  async connect(options: AcpAdapterConnectOptions): Promise<AcpClientConnection> {
    this.handlers = options.handlers
    this.signal = options.signal
    if (this.options.session) await this.readCapabilities(this.options.session.id)
    return {
      signal: options.signal,
      initialize: async (): Promise<InitializeResponse> => {
        const { sessionCapabilities, ...agentCapabilities } = this.actualCapabilities ?? {}
        return {
          protocolVersion: 1,
          agentCapabilities: {
            ...agentCapabilities,
            auth: undefined,
            loadSession: true,
            sessionCapabilities: {
              ...sessionCapabilities,
              list: {},
              resume: undefined,
              close: undefined,
              delete: undefined,
              additionalDirectories: undefined,
              systemPrompt: undefined,
              title: undefined,
            },
          },
          authMethods: [],
        }
      },
      authenticationStatus: async () => undefined,
      authenticate: async () => { throw new Error('Hiraku sessions do not support ACP authentication') },
      logout: async () => { throw new Error('Hiraku sessions do not support ACP logout') },
      newSession: async (): Promise<NewSessionResponse> => {
        const created = await api<{ id: string }>(this.base, {
          method: 'POST',
          body: JSON.stringify({ agent: this.options.agent, title: 'New Chat' }),
        })
        this.seen.set(created.id, new Set())
        this.cursors.set(created.id, 0)
        this.startStream(created.id, 0)
        return { sessionId: created.id }
      },
      loadSession: async (request): Promise<LoadSessionResponse> => {
        const sessionId = String(request.sessionId)
        this.stopStream(sessionId)
        const seen = new Set<number>()
        this.seen.set(sessionId, seen)
        const current = await api<Session>(`${this.base}/${encodeURIComponent(sessionId)}`)
        if (current.native_session_id) this.nativeSessionIds.set(sessionId, current.native_session_id)
        const events = await this.readHistory(sessionId)
        let configOptions: LoadSessionResponse['configOptions']
        const pendingPermissions = new Map<string, HirakuEvent>()
        const resolvedPermissions = new Set<string>()
        const activePrompts: string[] = []
        for (const event of events) {
          this.options.onEvent?.(event, true)
          if (event.kind === 'agent_capabilities') {
            this.actualCapabilities = event.payload.capabilities as AgentCapabilities
            if (typeof event.payload.acp_session_id === 'string') {
              this.nativeSessionIds.set(sessionId, event.payload.acp_session_id)
            }
          }
          if (event.kind === 'session_config_options' || event.kind === 'config_option_update') {
            const raw = event.payload.options ?? event.payload.configOptions
            if (Array.isArray(raw)) configOptions = raw as NonNullable<LoadSessionResponse['configOptions']>
          }
          if (event.kind === 'permission_request' && typeof event.payload.permission_id === 'string') {
            pendingPermissions.set(event.payload.permission_id, event)
          }
          if (event.kind === 'permission_response' && typeof event.payload.permission_id === 'string') {
            resolvedPermissions.add(event.payload.permission_id)
          }
          if (event.kind === 'agent_message_chunk'
            && this.belongsToRootSession(sessionId, event)
            && typeof event.payload.client_id === 'string'
            && typeof event.payload.messageId === 'string') {
            this.assistantMessageIds.set(event.payload.client_id, event.payload.messageId)
          }
          if (event.kind === 'prompt' && typeof event.payload.client_id === 'string') activePrompts.push(event.payload.client_id)
          if ((event.kind === 'prompt_complete' || event.kind === 'error') && typeof event.payload.client_id === 'string') {
            const index = activePrompts.indexOf(event.payload.client_id)
            if (index !== -1) activePrompts.splice(index, 1)
          }
          if (event.kind === 'prompt_complete' || event.kind === 'error') this.finish(event)
          if (this.belongsToRootSession(sessionId, event)) {
            for (const item of notification(
              sessionId,
              event,
              typeof event.payload.client_id === 'string'
                ? this.assistantMessageIds.get(event.payload.client_id)
                : undefined,
            )) {
              await this.handlers?.sessionUpdate(item as unknown as AcpClientNotification)
            }
          }
          if ((event.kind === 'prompt_complete' || event.kind === 'error')
            && typeof event.payload.client_id === 'string') {
            this.assistantMessageIds.delete(event.payload.client_id)
          }
          seen.add(event.id)
        }
        const cursor = events.at(-1)?.id ?? 0
        this.cursors.set(sessionId, cursor)
        this.activePrompts.set(sessionId, activePrompts)
        const previousSessionId = this.activeSessionId
        this.activeSessionId = sessionId
        if (previousSessionId && previousSessionId !== sessionId
          && !(this.activePrompts.get(previousSessionId)?.length)) {
          this.stopStream(previousSessionId)
        }
        this.startStream(sessionId, cursor)
        for (const [permissionId, event] of pendingPermissions) {
          if (resolvedPermissions.has(permissionId)) continue
          void this.handlePermission(sessionId, event).catch((error: unknown) => this.options.onError?.(error))
        }
        this.options.onRunState?.(current.is_generating ?? false)
        return {
          sessionId,
          ...(configOptions ? { configOptions } : {}),
          _meta: { hiraku: { isGenerating: current.is_generating, status: current.status } },
        } as LoadSessionResponse
      },
      listSessions: async (): Promise<{ sessions: import('@agentclientprotocol/sdk').SessionInfo[] }> => {
        const sessions = await api<Session[]>(this.base)
        return {
          sessions: sessions
            .filter((session) => session.agent === this.options.agent)
            .map((session) => ({
              sessionId: session.id,
              cwd: session.worktree_path ?? this.options.workspace,
              title: session.title,
              _meta: { hiraku: { projectId: session.project_id, agent: session.agent } },
            } as import('@agentclientprotocol/sdk').SessionInfo)),
        }
      },
      deleteSession: async () => { throw new Error('Session deletion must use the Hiraku session API') },
      resumeSession: async () => { throw new Error('ACP resume is not supported by Hiraku sessions') },
      closeSession: async () => { throw new Error('Closing an ACP session would detach from durable Hiraku execution; use the Studio session API') },
      setSessionMode: async () => { throw new Error('ACP session modes are not supported by the Hiraku REST API') },
      setSessionConfigOption: async (request) => {
        await api(`${this.base}/${encodeURIComponent(String(request.sessionId))}/config-option`, {
          method: 'POST', body: JSON.stringify({ config_id: request.configId, value: request.value }),
        })
        return {} as import('@agentclientprotocol/sdk').SetSessionConfigOptionResponse
      },
      prompt: async (request: PromptRequest): Promise<PromptResponse> => {
        const sessionId = String(request.sessionId)
        const clientId = crypto.randomUUID()
        this.activePrompts.set(sessionId, [...(this.activePrompts.get(sessionId) ?? []), clientId])
        const text = request.prompt.flatMap((block) => block.type === 'text' ? [block.text] : []).join('\n')
        const pending = new Promise<PromptResponse>((resolve, reject) => {
          this.waiters.set(clientId, { resolve, reject })
        })
        try {
          await api(`${this.base}/${encodeURIComponent(sessionId)}/prompt`, {
            method: 'POST',
            body: JSON.stringify({ text, attachments: attachments(request.prompt), client_id: clientId }),
          })
        } catch (error) {
          this.waiters.delete(clientId)
          this.activePrompts.set(sessionId, (this.activePrompts.get(sessionId) ?? []).filter((id) => id !== clientId))
          throw error
        }
        return pending
      },
      cancel: async (sessionId) => {
        const pending = this.activePrompts.get(String(sessionId))?.at(-1)
        if (!pending) throw new Error('There is no active prompt to cancel')
        await api(`${this.base}/${encodeURIComponent(String(sessionId))}/prompt/cancel`, {
          method: 'POST', body: JSON.stringify({ client_id: pending }),
        })
      },
      close: (error) => {
        this.stopStream()
        this.rejectWaiters(error instanceof Error ? error : new Error('ACP transport disconnected'))
      },
    }
  }

  private async readCapabilities(sessionId: string) {
    const events = await this.readHistory(sessionId)
    const event = [...events].reverse().find((item) => item.kind === 'agent_capabilities')
    this.actualCapabilities = event?.payload.capabilities as AgentCapabilities | undefined
    if (typeof event?.payload.acp_session_id === 'string') {
      this.nativeSessionIds.set(sessionId, event.payload.acp_session_id)
    }
  }

  private belongsToRootSession(sessionId: string, event: HirakuEvent): boolean {
    const eventSessionId = event.payload.acp_session_id
    return !isNativeUpdate(event)
      || typeof eventSessionId !== 'string'
      || !this.nativeSessionIds.get(sessionId)
      || eventSessionId === this.nativeSessionIds.get(sessionId)
  }

  private async readHistory(sessionId: string): Promise<HirakuEvent[]> {
    const events: HirakuEvent[] = []
    let cursor = 0
    while (!this.signal?.aborted) {
      const batch = await api<HirakuEvent[]>(`${this.base}/${encodeURIComponent(sessionId)}/events?after=${cursor}`)
      events.push(...batch)
      if (batch.length < 500) return events
      cursor = batch.at(-1)?.id ?? cursor
    }
    return events
  }

  private startStream(sessionId: string, after: number) {
    if (this.signal?.aborted) return
    this.stopStream(sessionId)
    const source = new EventSource(`${this.base}/${encodeURIComponent(sessionId)}/events/stream?after=${after}`, { withCredentials: true })
    this.eventSources.set(sessionId, source)
    source.onmessage = (message) => {
      const id = Number(message.lastEventId)
      const seen = this.seen.get(sessionId) ?? new Set<number>()
      this.seen.set(sessionId, seen)
      if (!id || seen.has(id)) return
      const event = { id, ...JSON.parse(message.data) } as HirakuEvent
      seen.add(id)
      this.cursors.set(sessionId, Math.max(this.cursors.get(sessionId) ?? 0, id))
      this.dispatchEvent(sessionId, event)
    }
    this.signal?.addEventListener('abort', () => this.stopStream(sessionId), { once: true })
  }

  private dispatchEvent(sessionId: string, event: HirakuEvent) {
    this.options.onEvent?.(event, false)
    if (event.kind === 'agent_capabilities') {
      this.actualCapabilities = event.payload.capabilities as AgentCapabilities
      if (typeof event.payload.acp_session_id === 'string') {
        this.nativeSessionIds.set(sessionId, event.payload.acp_session_id)
      }
    }
    if (event.kind === 'permission_request') {
      void this.handlePermission(sessionId, event).catch((error: unknown) => this.options.onError?.(error))
      return
    }
    if (!this.belongsToRootSession(sessionId, event)) return
    if (event.kind === 'agent_message_chunk'
      && typeof event.payload.client_id === 'string'
      && typeof event.payload.messageId === 'string') {
      this.assistantMessageIds.set(event.payload.client_id, event.payload.messageId)
    }
    if (event.kind === 'prompt_complete' || event.kind === 'error') this.finish(event)
    for (const item of notification(
      sessionId,
      event,
      typeof event.payload.client_id === 'string'
        ? this.assistantMessageIds.get(event.payload.client_id)
        : undefined,
    )) void this.handlers?.sessionUpdate(item as unknown as AcpClientNotification)
    if ((event.kind === 'prompt_complete' || event.kind === 'error')
      && typeof event.payload.client_id === 'string') {
      this.assistantMessageIds.delete(event.payload.client_id)
    }
  }

  private async handlePermission(sessionId: string, event: HirakuEvent) {
    const permissionId = event.payload.permission_id
    const options = event.payload.options
    const toolCall = event.payload.tool_call
    if (typeof permissionId !== 'string' || !Array.isArray(options) || !toolCall || typeof toolCall !== 'object') return
    const request: RequestPermissionRequest = {
      sessionId,
      toolCall: toolCall as ToolCall,
      options: options as RequestPermissionRequest['options'],
    }
    const result = await this.handlers?.requestPermission(
      request as unknown as AcpClientPermissionRequest,
      this.signal ?? new AbortController().signal,
    )
    if (!result) return
    const selection = result.outcome
    const optionId = selection.outcome === 'selected' ? selection.optionId : undefined
    await api(`${this.base}/${encodeURIComponent(sessionId)}/permissions/${encodeURIComponent(permissionId)}`, {
      method: 'POST',
      body: JSON.stringify(optionId ? { option_id: optionId } : { cancel: true }),
    })
  }

  private finish(event: HirakuEvent) {
    const clientId = event.payload.client_id
    if (!clientId) return
    const waiter = this.waiters.get(clientId)
    if (!waiter) return
    this.waiters.delete(clientId)
    for (const [sessionId, pending] of this.activePrompts) {
      if (!pending.includes(clientId)) continue
      const remaining = pending.filter((id) => id !== clientId)
      this.activePrompts.set(sessionId, remaining)
      if (!remaining.length && sessionId !== this.activeSessionId) this.stopStream(sessionId)
    }
    if (event.kind === 'error' && event.payload.outcome !== 'cancelled') {
      waiter.reject(new Error(event.payload.message ?? 'The agent could not complete this response'))
    } else {
      waiter.resolve({ stopReason: stopReason(event.payload) })
    }
  }

  private stopStream(sessionId?: string) {
    if (sessionId) {
      this.eventSources.get(sessionId)?.close()
      this.eventSources.delete(sessionId)
      return
    }
    for (const source of this.eventSources.values()) source.close()
    this.eventSources.clear()
  }

  private rejectWaiters(error: Error) {
    for (const waiter of this.waiters.values()) waiter.reject(error)
    this.waiters.clear()
    this.stopStream()
  }
}
