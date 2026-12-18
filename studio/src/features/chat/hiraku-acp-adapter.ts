import type {
  AcpAdapterConnectOptions,
  AcpClientAdapter,
  AcpClientConnection,
} from '@hafbit/react-acp/core'
import { api } from '../../lib/api.ts'
import type { Session, ChatPromptAttachment } from '@/types/studio'
import type { SessionEvent, SessionEventPayload } from './types'

type HirakuEvent = SessionEvent & { created_at?: string }
type AcpNotification = Parameters<AcpAdapterConnectOptions['handlers']['sessionUpdate']>[0]
type AcpUpdate = AcpNotification['update']
type AcpPrompt = Parameters<AcpClientConnection['prompt']>[0]
type AcpPromptResponse = Awaited<ReturnType<AcpClientConnection['prompt']>>
type AcpPermissionRequest = Parameters<AcpAdapterConnectOptions['handlers']['requestPermission']>[0]
type AcpCapabilities = Awaited<ReturnType<AcpClientConnection['initialize']>>['agentCapabilities']
type AcpLoadSession = Awaited<ReturnType<AcpClientConnection['loadSession']>>
type AcpConfigOption = NonNullable<AcpLoadSession['configOptions']>[number]
type AcpNewSession = Awaited<ReturnType<AcpClientConnection['newSession']>>
type AcpSessionInfo = Awaited<ReturnType<AcpClientConnection['listSessions']>>['sessions'][number]
type PromptWaiter = { resolve: (response: AcpPromptResponse) => void; reject: (error: Error) => void }
type AdapterOptions = {
  projectId: string
  agent: string
  workspace: string
  session?: Session
  onEvent?: (event: HirakuEvent, replay?: boolean) => void
  onRunState?: (isRunning: boolean) => void
  onError?: (error: unknown) => void
}

const stopReason = (payload: SessionEventPayload): AcpPromptResponse['stopReason'] => {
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
): AcpNotification[] {
  if (event.kind === 'prompt') {
    const promptId = event.payload.client_id ?? `event-${event.id}`
    const content: AcpPrompt['prompt'] = []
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
      },
      _meta: {
        hiraku: {
          eventId: event.id,
          clientId: promptId,
          createdAt: event.created_at,
          contentIndex: index,
          sentAt: event.created_at ? Date.parse(event.created_at) : undefined,
        },
      },
    }))
  }
  if (event.kind === 'prompt_complete' || event.kind === 'error') {
    return []
  }
  if (event.kind === 'session_config_options') {
    const configOptions = event.payload.options ?? []
    return [{
      sessionId,
      update: { sessionUpdate: 'config_option_update', configOptions } as AcpUpdate,
      _meta: { hiraku: { eventId: event.id, createdAt: event.created_at } },
    }]
  }
  if (!isNativeUpdate(event)) return []

  const { acp_session_id, client_id, ...nativeUpdate } = event.payload
  const update = {
    ...nativeUpdate,
    sessionUpdate: nativeUpdate.sessionUpdate ?? event.kind,
  } as AcpUpdate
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
  }]
}

function attachments(content: AcpPrompt['prompt']): ChatPromptAttachment[] {
  const result: ChatPromptAttachment[] = []
  for (const [index, block] of content.entries()) {
    if (block.type === 'text') continue
    if (block.type === 'image' && typeof block.data === 'string' && typeof block.mimeType === 'string') {
      result.push({
        id: `acp-image-${index}`,
        name: `Image ${index + 1}`,
        type: 'image',
        content_type: block.mimeType,
        content: [{ type: 'image', data: block.data, mime_type: block.mimeType }],
      })
      continue
    }
    if (block.type === 'resource_link') {
      throw new Error('ACP resource links are not supported by the Studio attachment API')
    }
    if (block.type === 'resource') {
      const resource = block.resource
      if ('text' in resource && typeof resource.text === 'string') {
        result.push({
          id: `acp-file-${index}`, name: 'Attached file', type: 'file',
          content_type: resource.mimeType ?? undefined,
          content: [{ type: 'text', text: resource.text }],
        })
      } else if ('blob' in resource && typeof resource.blob === 'string' && typeof resource.mimeType === 'string') {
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
  private readonly sessionState = new Map<string, {
    seen: Set<number>
    activePrompts: Set<string>
    syntheticPromptIds: Set<string>
    syntheticPromptMessageIds: Set<string>
    assistantMessageIds: Map<string, string>
    pendingPermissions: Map<string, HirakuEvent>
    permissionWaits: Set<string>
    configOptions?: AcpLoadSession['configOptions']
    nativeSessionId?: string
    cursor: number
    stream?: EventSource
  }>()
  private readonly initialHistory = new Map<string, HirakuEvent[]>()
  private activeSessionId?: string
  private handlers?: AcpAdapterConnectOptions['handlers']
  private signal?: AbortSignal
  private actualCapabilities?: AcpCapabilities

  constructor(options: AdapterOptions) {
    this.options = options
    this.base = `/api/v1/projects/${encodeURIComponent(options.projectId)}/sessions`
    if (options.session?.native_session_id) {
      this.state(options.session.id).nativeSessionId = options.session.native_session_id
    }
  }

  async connect(options: AcpAdapterConnectOptions): Promise<AcpClientConnection> {
    this.handlers = options.handlers
    this.signal = options.signal
    if (this.options.session) {
      const sessionId = this.options.session.id
      const events = await this.readHistory(sessionId, 0)
      this.initialHistory.set(sessionId, events)
      const capabilityEvent = [...events].reverse().find((event) => event.kind === 'agent_capabilities')
      this.actualCapabilities = capabilityEvent?.payload.capabilities as AcpCapabilities | undefined
    }
    return {
      signal: options.signal,
      initialize: async () => {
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
      newSession: async (): Promise<AcpNewSession> => {
        const created = await api<{ id: string }>(this.base, {
          method: 'POST',
          body: JSON.stringify({ agent: this.options.agent, title: 'New Chat' }),
        })
        this.state(created.id)
        this.startStream(created.id, 0)
        return { sessionId: created.id }
      },
      loadSession: async (request): Promise<AcpLoadSession> => {
        const sessionId = String(request.sessionId)
        this.stopStream(sessionId)
        const state = this.state(sessionId)
        const current = await api<Session>(`${this.base}/${encodeURIComponent(sessionId)}`)
        if (current.native_session_id) state.nativeSessionId = current.native_session_id
        const cached = this.initialHistory.get(sessionId)
        this.initialHistory.delete(sessionId)
        const events = cached
          ? [...cached, ...await this.readHistory(sessionId, cached.at(-1)?.id ?? 0)]
          : await this.readHistory(sessionId, 0)
        state.seen.clear()
        state.cursor = 0
        state.activePrompts.clear()
        state.syntheticPromptIds.clear()
        state.syntheticPromptMessageIds.clear()
        state.assistantMessageIds.clear()
        state.pendingPermissions.clear()
        state.configOptions = undefined
        for (const event of events) await this.ingest(sessionId, event, true)
        const configOptions = state.configOptions
        const previousSessionId = this.activeSessionId
        this.activeSessionId = sessionId
        if (previousSessionId && previousSessionId !== sessionId
          && !this.state(previousSessionId).activePrompts.size) {
          this.stopStream(previousSessionId)
        }
        this.startStream(sessionId, state.cursor)
        this.resumePendingPermissions(sessionId)
        this.options.onRunState?.(Boolean(current.is_generating || state.activePrompts.size))
        return {
          ...(configOptions ? { configOptions } : {}),
          _meta: { hiraku: { isGenerating: current.is_generating, status: current.status } },
        }
      },
      listSessions: async () => {
        const sessions = await api<Session[]>(this.base)
        return {
          sessions: sessions
            .filter((session) => session.agent === this.options.agent)
            .map((session) => ({
              sessionId: session.id,
              cwd: session.worktree_path ?? this.options.workspace,
              title: session.title,
              _meta: { hiraku: { projectId: session.project_id, agent: session.agent } },
            } satisfies AcpSessionInfo)),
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
        return { configOptions: this.state(String(request.sessionId)).configOptions ?? [] }
      },
      prompt: async (request: AcpPrompt): Promise<AcpPromptResponse> => {
        const sessionId = String(request.sessionId)
        const clientId = crypto.randomUUID()
        this.state(sessionId).activePrompts.add(clientId)
        this.options.onRunState?.(true)
        const text = request.prompt.flatMap((block) => block.type === 'text' ? [block.text] : []).join('\n')
        const pending = new Promise<AcpPromptResponse>((resolve, reject) => {
          this.waiters.set(clientId, { resolve, reject })
        })
        try {
          await api(`${this.base}/${encodeURIComponent(sessionId)}/prompt`, {
            method: 'POST',
            body: JSON.stringify({ text, attachments: attachments(request.prompt), client_id: clientId }),
          })
        } catch (error) {
          this.waiters.delete(clientId)
          this.state(sessionId).activePrompts.delete(clientId)
          this.options.onRunState?.(this.state(sessionId).activePrompts.size > 0)
          throw error
        }
        return pending
      },
      cancel: async (sessionId) => {
        const pending = [...this.state(String(sessionId)).activePrompts].at(-1)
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

  private state(sessionId: string) {
    let state = this.sessionState.get(sessionId)
    if (!state) {
      state = {
        seen: new Set(),
        activePrompts: new Set(),
        syntheticPromptIds: new Set(),
        syntheticPromptMessageIds: new Set(),
        assistantMessageIds: new Map(),
        pendingPermissions: new Map(),
        permissionWaits: new Set(),
        cursor: 0,
      }
      this.sessionState.set(sessionId, state)
    }
    return state
  }

  private belongsToRootSession(sessionId: string, event: HirakuEvent): boolean {
    const eventSessionId = event.payload.acp_session_id
    return !isNativeUpdate(event)
      || typeof eventSessionId !== 'string'
      || !this.state(sessionId).nativeSessionId
      || eventSessionId === this.state(sessionId).nativeSessionId
  }

  private async readHistory(sessionId: string, after: number): Promise<HirakuEvent[]> {
    const events: HirakuEvent[] = []
    let cursor = after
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
    this.state(sessionId).stream = source
    source.onmessage = (message) => {
      const id = Number(message.lastEventId)
      if (!id) return
      const event = { ...JSON.parse(message.data), id } as HirakuEvent
      void this.ingest(sessionId, event, false)
    }
    this.signal?.addEventListener('abort', () => this.stopStream(sessionId), { once: true })
  }

  private async ingest(sessionId: string, event: HirakuEvent, replay: boolean) {
    const state = this.state(sessionId)
    if (!event.id || state.seen.has(event.id)) return
    state.seen.add(event.id)
    state.cursor = Math.max(state.cursor, event.id)
    this.options.onEvent?.(event, replay)

    if (event.kind === 'agent_capabilities') {
      this.actualCapabilities = event.payload.capabilities as AcpCapabilities
      if (typeof event.payload.acp_session_id === 'string' && !state.nativeSessionId) {
        state.nativeSessionId = event.payload.acp_session_id
      }
    }
    if (event.kind === 'session_config_options' || event.kind === 'config_option_update') {
      const configOptions = event.payload.options ?? event.payload.configOptions
      if (Array.isArray(configOptions)) state.configOptions = configOptions as AcpConfigOption[]
    }
    if (event.kind === 'permission_request') {
      if (typeof event.payload.permission_id === 'string') {
        state.pendingPermissions.set(event.payload.permission_id, event)
      }
      if (!replay) this.resumePendingPermissions(sessionId)
      return
    }
    if (event.kind === 'permission_response' && typeof event.payload.permission_id === 'string') {
      state.pendingPermissions.delete(event.payload.permission_id)
      return
    }

    const clientId = typeof event.payload.client_id === 'string' ? event.payload.client_id : undefined
    if (event.kind === 'prompt' && clientId) {
      state.activePrompts.add(clientId)
      state.syntheticPromptIds.add(clientId)
      if (typeof event.payload.message_id === 'string') {
        state.syntheticPromptMessageIds.add(event.payload.message_id)
      }
      if (sessionId === this.activeSessionId) this.options.onRunState?.(state.activePrompts.size > 0)
    }

    // Turn lifecycle events belong to the Hiraku prompt, even when a native ACP
    // session id is missing or belongs to a nested tool session.
    if (event.kind === 'prompt_complete' || event.kind === 'error') {
      this.finish(sessionId, event)
    }
    if (!this.belongsToRootSession(sessionId, event)) return
    if (event.kind === 'agent_message_chunk' && clientId
      && typeof event.payload.messageId === 'string') {
      state.assistantMessageIds.set(clientId, event.payload.messageId)
    }
    if (event.kind === 'user_message_chunk'
      && ((clientId && state.syntheticPromptIds.has(clientId))
        || (typeof event.payload.messageId === 'string'
          && state.syntheticPromptMessageIds.has(event.payload.messageId)))) {
      return
    }
    for (const item of notification(sessionId, event)) {
      await this.handlers?.sessionUpdate(item)
    }
  }

  private resumePendingPermissions(sessionId: string) {
    const state = this.state(sessionId)
    for (const [permissionId, event] of state.pendingPermissions) {
      if (state.permissionWaits.has(permissionId)) continue
      state.permissionWaits.add(permissionId)
      void this.handlePermission(sessionId, event)
        .catch((error: unknown) => this.options.onError?.(error))
        .finally(() => state.permissionWaits.delete(permissionId))
    }
  }

  private async handlePermission(sessionId: string, event: HirakuEvent) {
    const permissionId = event.payload.permission_id
    const options = event.payload.options
    const toolCall = event.payload.tool_call
    if (typeof permissionId !== 'string' || !Array.isArray(options) || !toolCall || typeof toolCall !== 'object') return
    const request: AcpPermissionRequest = {
      sessionId,
      toolCall: toolCall as AcpPermissionRequest['toolCall'],
      options: options as AcpPermissionRequest['options'],
    }
    const result = await this.handlers?.requestPermission(request, this.signal ?? new AbortController().signal)
    if (!result) return
    const selection = result.outcome
    const optionId = selection.outcome === 'selected' ? selection.optionId : undefined
    await api(`${this.base}/${encodeURIComponent(sessionId)}/permissions/${encodeURIComponent(permissionId)}`, {
      method: 'POST',
      body: JSON.stringify(optionId ? { option_id: optionId } : { cancel: true }),
    })
    this.state(sessionId).pendingPermissions.delete(permissionId)
  }

  private finish(sessionId: string, event: HirakuEvent) {
    const state = this.state(sessionId)
    const clientId = typeof event.payload.client_id === 'string'
      ? event.payload.client_id
      : [...state.activePrompts].at(-1)
    if (clientId) {
      state.activePrompts.delete(clientId)
      state.assistantMessageIds.delete(clientId)
    }
    if (!state.activePrompts.size && sessionId !== this.activeSessionId) this.stopStream(sessionId)
    if (sessionId === this.activeSessionId) this.options.onRunState?.(state.activePrompts.size > 0)
    if (!clientId) return
    const waiter = this.waiters.get(clientId)
    if (!waiter) return
    this.waiters.delete(clientId)
    if ((event.kind === 'error' && event.payload.outcome !== 'cancelled')
      || event.payload.outcome === 'interrupted'
      || event.payload.outcome === 'failed'
      || event.payload.outcome === 'unknown') {
      waiter.reject(new Error(event.payload.message ?? `The turn ${event.payload.outcome ?? 'failed'}`))
    } else {
      waiter.resolve({ stopReason: stopReason(event.payload) })
    }
  }

  private stopStream(sessionId?: string) {
    if (sessionId) {
      const state = this.sessionState.get(sessionId)
      state?.stream?.close()
      if (state) state.stream = undefined
      return
    }
    for (const state of this.sessionState.values()) {
      state.stream?.close()
      state.stream = undefined
    }
  }

  private rejectWaiters(error: Error) {
    for (const waiter of this.waiters.values()) waiter.reject(error)
    this.waiters.clear()
    this.stopStream()
  }
}
