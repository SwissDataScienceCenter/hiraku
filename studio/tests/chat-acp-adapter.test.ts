import assert from 'node:assert/strict'
import { test } from 'node:test'
import { AcpThreadController, createAcpThreadState, projectAcpThreadMessages, reduceAcpThreadState } from '@hafbit/react-acp/core'
import type { AcpAdapterConnectOptions } from '@hafbit/react-acp/core'
import type { Session } from '../src/types/studio.ts'
import { HirakuAcpAdapter } from '../src/features/chat/hiraku-acp-adapter.ts'
import { describeToolCall, toolActivitySubject } from '../src/features/chat/tool-display.ts'

type StoredEvent = {
  id: number
  source: string
  kind: string
  payload: Record<string, unknown>
  created_at: string
}
type RequestPermissionResponse = Awaited<ReturnType<AcpAdapterConnectOptions['handlers']['requestPermission']>>
type SessionNotification = Parameters<AcpAdapterConnectOptions['handlers']['sessionUpdate']>[0]

class FakeEventSource {
  static instances: FakeEventSource[] = []
  onmessage: ((message: MessageEvent<string>) => void) | null = null
  closed = false
  readonly url: string

  constructor(url: string) {
    this.url = url
    FakeEventSource.instances.push(this)
  }

  close() { this.closed = true }

  emit(id: number, event: Omit<StoredEvent, 'id'>) {
    this.onmessage?.({ lastEventId: String(id), data: JSON.stringify(event) } as MessageEvent<string>)
  }
}

function jsonResponse(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
}

test('adapter replays native events, awaits prompt completion and disconnects without cancelling', async () => {
  const previousFetch = globalThis.fetch
  const previousEventSource = globalThis.EventSource
  const stored: StoredEvent[] = [
    { id: 1, source: 'user', kind: 'prompt', payload: { client_id: 'old-turn', message_id: 'user-1', text: 'Earlier question' }, created_at: '2026-01-01T00:00:00Z' },
    { id: 2, source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', acp_session_id: 'native-1', client_id: 'old-turn', messageId: 'assistant-1', content: { type: 'text', text: 'Earlier answer' }, _meta: { provider: 'mock' } }, created_at: '2026-01-01T00:00:01Z' },
    { id: 3, source: 'agent', kind: 'prompt_complete', payload: { client_id: 'old-turn', outcome: 'completed', stop_reason: 'end_turn' }, created_at: '2026-01-01T00:00:02Z' },
    { id: 4, source: 'agent', kind: 'permission_request', payload: { permission_id: 'permission-1', tool_call: { toolCallId: 'tool-1', title: 'Read file', rawInput: { path: 'data.csv' } }, options: [{ optionId: 'allow', name: 'Allow once', kind: 'allow_once' }] }, created_at: '2026-01-01T00:00:03Z' },
    { id: 5, source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', acp_session_id: 'native-child', client_id: 'old-turn', messageId: 'child-message', content: { type: 'text', text: 'Child answer' } }, created_at: '2026-01-01T00:00:03Z' },
  ]
  const calls: { path: string; method: string; body?: Record<string, unknown> }[] = []
  let session2Events: StoredEvent[] = []
  let session2Running = false
  globalThis.EventSource = FakeEventSource as unknown as typeof EventSource
  globalThis.fetch = async (input, init = {}) => {
    const path = String(input)
    const method = init.method ?? 'GET'
    const body = typeof init.body === 'string' ? JSON.parse(init.body) as Record<string, unknown> : undefined
    calls.push({ path, method, body })
    if (path.includes('/events?after=')) {
      const after = Number(new URL(`http://studio.local${path}`).searchParams.get('after'))
      const events = path.includes('/session-1/') ? stored : session2Events
      return jsonResponse(events.filter((event) => event.id > after))
    }
    if (/\/sessions\/session-[12]$/.test(path)) {
      return jsonResponse({ id: path.split('/').at(-1), is_generating: path.includes('/session-2') && session2Running, status: 'active' })
    }
    if (path.endsWith('/prompt')) return jsonResponse({ status: 'queued' }, 202)
    if (path.endsWith('/prompt/cancel')) return jsonResponse({ status: 'cancelling' }, 202)
    if (path.endsWith('/config-option')) return jsonResponse({ status: 'updated' }, 202)
    if (path.includes('/permissions/')) return jsonResponse({ status: 'decided' }, 202)
    if (path.endsWith('/events')) return jsonResponse([])
    return jsonResponse({ detail: `Unexpected request: ${method} ${path}` }, 404)
  }

  try {
    const updates: SessionNotification[] = []
    const observedEvents: { event: StoredEvent; replay: boolean | undefined }[] = []
    let resolvePermission: ((response: RequestPermissionResponse) => void) | undefined
    const adapter = new HirakuAcpAdapter({
      projectId: 'project-1', agent: 'mock', workspace: '/tmp/project',
      session: { id: 'session-1', native_session_id: 'native-1' } as Session,
      onEvent: (event, replay) => { observedEvents.push({ event: event as StoredEvent, replay }) },
    })
    const connection = await adapter.connect({
      signal: new AbortController().signal,
      handlers: {
        sessionUpdate: (update) => { updates.push(update) },
        requestPermission: () => new Promise((resolve) => { resolvePermission = resolve }),
      },
    })
    const initialized = await connection.initialize({ protocolVersion: 1, clientInfo: { name: 'test', version: '1' } })
    assert.equal(initialized.protocolVersion, 1)
    assert.equal(initialized.agentCapabilities.loadSession, true)
    assert.equal(initialized.agentCapabilities.promptCapabilities?.image, undefined)

    await connection.loadSession({ sessionId: 'session-1', cwd: '/tmp/project', mcpServers: [] })
    assert.equal(updates.length, 2, 'history is replayed through the ACP sessionUpdate handler')
    const replayedNotifications = updates.splice(0)
    assert.ok(observedEvents.some(({ event }) => event.payload.messageId === 'child-message'), 'Hiraku still observes child activity')
    assert.ok(observedEvents.every(({ replay }) => replay === true), 'history replay is distinguished from live events')
    assert.ok(!replayedNotifications.some((item) => item.update.sessionUpdate === 'agent_message_chunk' && item.update.messageId === 'child-message'), 'child messages stay out of the parent ACP transcript')
    const native = replayedNotifications[1]!
    assert.deepEqual(native.update, {
      sessionUpdate: 'agent_message_chunk', messageId: 'assistant-1', content: { type: 'text', text: 'Earlier answer' }, _meta: { provider: 'mock' },
    })
    assert.equal((native._meta?.hiraku as { nativeSessionId: string }).nativeSessionId, 'native-1')
    let replayedState = createAcpThreadState()
    replayedState = reduceAcpThreadState(replayedState, { type: 'session.attached', sessionId: 'session-1' })
    for (const notification of replayedNotifications) {
      replayedState = reduceAcpThreadState(replayedState, { type: 'session.update', notification })
    }
    // The reducer supports completion, but the adapter has no public controller
    // callback for dispatching this event during replay.
    assert.equal(replayedState.sessions['session-1']?.messages.find((message) => message.id === 'assistant-1')?.status?.type, 'running')
    replayedState = reduceAcpThreadState(replayedState, { type: 'session.prompt_stopped', sessionId: 'session-1', response: { stopReason: 'end_turn' } })
    assert.equal(replayedState.sessions['session-1']?.messages.find((message) => message.id === 'assistant-1')?.status?.type, 'complete')

    await new Promise<void>((resolve) => setImmediate(resolve))
    assert.ok(resolvePermission, 'pending server permission is restored into react-acp')
    resolvePermission({ outcome: { outcome: 'selected', optionId: 'allow' } })
    await new Promise<void>((resolve) => setImmediate(resolve))
    const permissionDecision = calls.find((call) => call.path.includes('/permissions/permission-1'))
    assert.deepEqual(permissionDecision?.body, { option_id: 'allow' })

    const stream = FakeEventSource.instances.at(-1)!
    stream.emit(6, { source: 'agent', kind: 'agent_thought_chunk', payload: { sessionUpdate: 'agent_thought_chunk', content: { type: 'text', text: 'Thinking' }, acp_session_id: 'native-1' }, created_at: '2026-01-01T00:00:04Z' })
    stream.emit(6, { source: 'agent', kind: 'agent_thought_chunk', payload: { sessionUpdate: 'agent_thought_chunk', content: { type: 'text', text: 'Duplicate' } }, created_at: '2026-01-01T00:00:04Z' })
    assert.equal(updates.length, 1)
    assert.equal(updates[0].update.sessionUpdate, 'agent_thought_chunk')

    await connection.setSessionConfigOption({ sessionId: 'session-1', configId: 'model', value: 'large' })
    assert.deepEqual(calls.find((call) => call.path.endsWith('/config-option'))?.body, { config_id: 'model', value: 'large' })

    const prompt = connection.prompt({
      sessionId: 'session-1',
      prompt: [
        { type: 'text', text: 'Analyze this' },
        { type: 'image', mimeType: 'image/png', data: 'aW1hZ2U=' },
      ],
    })
    await new Promise<void>((resolve) => setImmediate(resolve))
    const submission = calls.find((call) => call.path.endsWith('/prompt'))!
    const clientId = submission.body?.client_id as string
    const attachments = submission.body?.attachments as { content_type?: string }[]
    assert.equal(attachments[0].content_type, 'image/png')

    let completed = false
    void prompt.then(() => { completed = true })
    await new Promise<void>((resolve) => setImmediate(resolve))
    assert.equal(completed, false, 'HTTP acceptance must not resolve the ACP prompt')
    stream.emit(7, { source: 'user', kind: 'prompt', payload: { client_id: clientId, message_id: 'user-2', text: 'Analyze this' }, created_at: '2026-01-01T00:00:05Z' })
    stream.emit(8, { source: 'agent', kind: 'prompt_complete', payload: { client_id: clientId, outcome: 'completed', stop_reason: 'end_turn' }, created_at: '2026-01-01T00:00:06Z' })
    assert.deepEqual(await prompt, { stopReason: 'end_turn' })
    assert.ok(observedEvents.slice(5).every(({ replay }) => replay === false), 'live events are marked separately')

    const cancelledPrompt = connection.prompt({ sessionId: 'session-1', prompt: [{ type: 'text', text: 'Cancel this turn' }] })
    await new Promise<void>((resolve) => setImmediate(resolve))
    const cancelledId = calls.filter((call) => call.path.endsWith('/prompt')).at(-1)?.body?.client_id as string
    await connection.cancel('session-1')
    assert.deepEqual(calls.filter((call) => call.path.endsWith('/prompt/cancel')).at(-1)?.body, { client_id: cancelledId })
    stream.emit(9, { source: 'agent', kind: 'prompt_complete', payload: { client_id: cancelledId, outcome: 'cancelled', stop_reason: 'cancelled' }, created_at: '2026-01-01T00:00:07Z' })
    assert.deepEqual(await cancelledPrompt, { stopReason: 'cancelled' })
    const cancellationCount = calls.filter((call) => call.path.endsWith('/prompt/cancel')).length

    const failedPrompt = connection.prompt({ sessionId: 'session-1', prompt: [{ type: 'text', text: 'Fail this turn' }] })
    await new Promise<void>((resolve) => setImmediate(resolve))
    const failedId = calls.filter((call) => call.path.endsWith('/prompt')).at(-1)?.body?.client_id as string
    const failedResult = assert.rejects(failedPrompt, /Mock failure/)
    stream.emit(10, { source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', messageId: 'partial-1', content: { type: 'text', text: 'Partial response' }, client_id: failedId }, created_at: '2026-01-01T00:00:08Z' })
    stream.emit(11, { source: 'agent', kind: 'error', payload: { client_id: failedId, outcome: 'failed', message: 'Mock failure' }, created_at: '2026-01-01T00:00:09Z' })
    await failedResult
    assert.ok(updates.some((item) => item.update.sessionUpdate === 'agent_message_chunk'))
    let failedState = createAcpThreadState()
    failedState = reduceAcpThreadState(failedState, { type: 'session.attached', sessionId: 'session-1' })
    for (const update of updates) failedState = reduceAcpThreadState(failedState, { type: 'session.update', notification: update })
    assert.ok(failedState.sessions['session-1']?.messages.some((message) => message.id === 'partial-1'))

    stream.emit(12, {
      source: 'agent', kind: 'permission_request',
      payload: {
        permission_id: 'permission-2',
        tool_call: { toolCallId: 'tool-2', title: 'Write file', rawInput: { path: 'result.csv' } },
        options: [{ optionId: 'reject', name: 'Reject once', kind: 'reject_once' }],
      },
      created_at: '2026-01-01T00:00:10Z',
    })
    await new Promise<void>((resolve) => setImmediate(resolve))
    assert.ok(resolvePermission, 'live permission requests are sent to react-acp')
    resolvePermission({ outcome: { outcome: 'selected', optionId: 'reject' } })
    await new Promise<void>((resolve) => setImmediate(resolve))
    assert.deepEqual(calls.find((call) => call.path.includes('/permissions/permission-2'))?.body, { option_id: 'reject' })

    const switchingPrompt = connection.prompt({ sessionId: 'session-1', prompt: [{ type: 'text', text: 'Complete after switching sessions' }] })
    await new Promise<void>((resolve) => setImmediate(resolve))
    const switchingId = calls.filter((call) => call.path.endsWith('/prompt')).at(-1)?.body?.client_id as string
    const switched = await connection.loadSession({ sessionId: 'session-2', cwd: '/tmp/project', mcpServers: [] })
    assert.equal(switched._meta?.hiraku && typeof switched._meta.hiraku === 'object', true)
    assert.equal(stream.closed, false, 'the old session stream remains attached while its prompt is running')
    const switchedStream = FakeEventSource.instances.at(-1)!
    assert.match(switchedStream.url, /session-2\/events\/stream/)
    const parentUpdateCount = updates.length
    stream.emit(13, { source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', acp_session_id: 'native-child', client_id: switchingId, messageId: 'live-child-message', content: { type: 'text', text: 'Child work' } }, created_at: '2026-01-01T00:00:11Z' })
    assert.equal(updates.length, parentUpdateCount, 'live child updates are excluded from the root ACP thread')
    assert.ok(observedEvents.some(({ event }) => event.payload.messageId === 'live-child-message'), 'Hiraku still observes live child activity')
    stream.emit(14, { source: 'agent', kind: 'prompt_complete', payload: { client_id: switchingId, outcome: 'completed', stop_reason: 'end_turn' }, created_at: '2026-01-01T00:00:12Z' })
    assert.deepEqual(await switchingPrompt, { stopReason: 'end_turn' })
    assert.equal(stream.closed, true, 'the old session stream closes after its prompt finishes')

    const interrupted = connection.prompt({ sessionId: 'session-2', prompt: [{ type: 'text', text: 'Keep running after disconnect' }] })
    await new Promise<void>((resolve) => setImmediate(resolve))
    const interruptedId = calls.filter((call) => call.path.endsWith('/prompt')).at(-1)?.body?.client_id as string
    connection.close()
    await assert.rejects(interrupted, /disconnected/)
    assert.equal(switchedStream.closed, true)
    assert.equal(calls.filter((call) => call.path.endsWith('/prompt/cancel')).length, cancellationCount)

    session2Running = true
    session2Events = [
      { id: 20, source: 'user', kind: 'prompt', payload: { client_id: interruptedId, message_id: 'user-3', text: 'Keep running after disconnect' }, created_at: '2026-01-01T00:00:13Z' },
      { id: 21, source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', acp_session_id: 'native-2', client_id: interruptedId, messageId: 'assistant-2', content: { type: 'text', text: 'Still working' } }, created_at: '2026-01-01T00:00:14Z' },
    ]
    const promptCountBeforeReconnect = calls.filter((call) => call.path.endsWith('/prompt')).length
    const reconnected = new HirakuAcpAdapter({
      projectId: 'project-1', agent: 'mock', workspace: '/tmp/project',
      session: { id: 'session-2', native_session_id: 'native-2' } as Session,
    })
    const reconnectedUpdates: SessionNotification[] = []
    const reconnectedConnection = await reconnected.connect({
      signal: new AbortController().signal,
      handlers: { sessionUpdate: (update) => { reconnectedUpdates.push(update) }, requestPermission: async () => ({ outcome: { outcome: 'cancelled' } }) },
    })
    const resumed = await reconnectedConnection.loadSession({ sessionId: 'session-2', cwd: '/tmp/project', mcpServers: [] })
    assert.equal(reconnectedUpdates.length, 2, 'refresh replays the in-flight turn history through ACP updates')
    assert.equal((resumed._meta?.hiraku as { isGenerating: boolean }).isGenerating, true)
    assert.equal(calls.filter((call) => call.path.endsWith('/prompt')).length, promptCountBeforeReconnect, 'refresh does not submit the prompt again')
    assert.equal(calls.filter((call) => call.path.endsWith('/prompt/cancel')).length, cancellationCount, 'refresh does not cancel backend execution')
    const reconnectStream = FakeEventSource.instances.at(-1)!
    reconnectStream.emit(22, { source: 'agent', kind: 'prompt_complete', payload: { client_id: interruptedId, outcome: 'completed', stop_reason: 'end_turn' }, created_at: '2026-01-01T00:00:15Z' })
    reconnectStream.emit(23, { source: 'workflow', kind: 'prompt', payload: { client_id: 'workflow-turn', message_id: 'workflow-user', text: 'Workflow-owned prompt' }, created_at: '2026-01-01T00:00:16Z' })
    reconnectStream.emit(24, { source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', acp_session_id: 'native-2', client_id: 'workflow-turn', messageId: 'workflow-assistant', content: { type: 'text', text: 'Workflow response' } }, created_at: '2026-01-01T00:00:17Z' })
    reconnectStream.emit(25, { source: 'agent', kind: 'prompt_complete', payload: { client_id: 'workflow-turn', outcome: 'completed', stop_reason: 'end_turn' }, created_at: '2026-01-01T00:00:18Z' })
    assert.ok(reconnectedUpdates.some((update) => update.update.sessionUpdate === 'user_message_chunk'
      && update.update.content.type === 'text' && update.update.content.text === 'Workflow-owned prompt'))
    assert.ok(reconnectedUpdates.some((update) => update.update.sessionUpdate === 'agent_message_chunk'
      && update.update.content.type === 'text' && update.update.content.text === 'Workflow response'))
    assert.equal(calls.filter((call) => call.path.endsWith('/prompt')).length, promptCountBeforeReconnect, 'external workflow prompts are observed without frontend resubmission')
    reconnectedConnection.close()
  } finally {
    globalThis.fetch = previousFetch
    globalThis.EventSource = previousEventSource
    FakeEventSource.instances = []
  }
})

test('react-acp projection retains native tool details for the Studio renderer', () => {
  assert.equal(toolActivitySubject({ command: 'python train.py --seed 42' }), 'python train.py --seed 42')
  assert.equal(toolActivitySubject({ file_path: 'research/notes.md' }), 'research/notes.md')
  assert.equal(toolActivitySubject({ path: 3 }), undefined)
  let state = createAcpThreadState()
  state = reduceAcpThreadState(state, { type: 'session.attached', sessionId: 'session-1' })
  const updates: SessionNotification[] = [
    {
      sessionId: 'session-1',
      update: { sessionUpdate: 'agent_message_chunk', messageId: 'assistant-1', content: { type: 'text', text: 'Answer' } },
    } as SessionNotification,
    {
      sessionId: 'session-1',
      update: { sessionUpdate: 'agent_thought_chunk', messageId: 'assistant-1', content: { type: 'text', text: 'Reasoning' } },
    } as SessionNotification,
    {
      sessionId: 'session-1',
      update: { sessionUpdate: 'tool_call', toolCallId: 'tool-1', name: 'filesystem.read_file', title: 'Read file', kind: 'read', status: 'pending', rawInput: { path: 'data.csv' } },
    } as SessionNotification,
    {
      sessionId: 'session-1',
      update: { sessionUpdate: 'tool_call_update', toolCallId: 'tool-1', status: 'completed', rawOutput: { text: 'file contents' } },
    } as SessionNotification,
  ]
  for (const notification of updates) {
    state = reduceAcpThreadState(state, { type: 'session.update', notification })
  }

  const session = state.sessions['session-1']!
  assert.equal(session.messages[0]?.pieces.length, 3)
  assert.equal(session.messages[0]?.pieces[0]?.type, 'content')
  assert.equal(session.messages[0]?.pieces[1]?.type, 'content')
  assert.equal(session.messages[0]?.pieces[2]?.type, 'tool')
  assert.equal(session.tools['tool-1']?.value.status, 'completed')
  const projectedTool = session.messages[0]?.pieces[2]
  assert.equal(projectedTool?.type, 'tool')
  if (projectedTool?.type !== 'tool') assert.fail('tool piece should be projected')
  const projectedPart = projectAcpThreadMessages(state, 'session-1')[0]?.content.find((part) => part.type === 'tool-call')
  assert.ok(projectedPart && projectedPart.type === 'tool-call')
  const details = describeToolCall(projectedPart)
  assert.equal(details.name, 'filesystem.read_file')
  assert.equal(details.title, 'Read file')
  assert.equal(details.kind, 'read')
  assert.equal(details.status, 'completed')
  assert.deepEqual(details.input, { path: 'data.csv' })
  assert.deepEqual(details.output, { text: 'file contents' })
  assert.deepEqual(describeToolCall({
    toolName: 'acp:other', argsText: '{}', args: {}, status: { type: 'complete' },
    artifact: { acp: { name: 'vendor.custom_action', title: 'Custom action', kind: 'vendor_extension', status: 'completed', rawOutput: null, content: [{ type: 'text', text: 'stale output' }] } },
  }).name, 'vendor.custom_action')
  assert.equal(describeToolCall({
    toolName: 'acp:other', argsText: '{}', args: {}, status: { type: 'complete' },
    artifact: { acp: { name: 'vendor.custom_action', title: 'Custom action', kind: 'vendor_extension', status: 'completed', rawOutput: null, content: [{ type: 'text', text: 'stale output' }] } },
  }).output, null, 'explicit null output remains a clearing patch')
})

test('Hiraku sessions hydrate react-acp headless state and receive external execution', async () => {
  const previousFetch = globalThis.fetch
  const previousEventSource = globalThis.EventSource
  const sessionEvents: Record<string, StoredEvent[]> = {
    'session-a': [
      { id: 1, source: 'user', kind: 'prompt', payload: { client_id: 'turn-a', message_id: 'user-a', text: 'Earlier A' }, created_at: '2026-01-01T00:00:00Z' },
      { id: 2, source: 'agent', kind: 'user_message_chunk', payload: { sessionUpdate: 'user_message_chunk', acp_session_id: 'native-a', client_id: 'turn-a', messageId: 'user-a', content: { type: 'text', text: 'Earlier A' } }, created_at: '2026-01-01T00:00:00Z' },
      { id: 3, source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', acp_session_id: 'native-a', client_id: 'turn-a', messageId: 'assistant-a', content: { type: 'text', text: 'Answer A' } }, created_at: '2026-01-01T00:00:01Z' },
      { id: 4, source: 'agent', kind: 'tool_call', payload: { sessionUpdate: 'tool_call', acp_session_id: 'native-a', toolCallId: 'tool-a', title: 'Read protected file', kind: 'read', status: 'pending', rawInput: { path: 'secret.txt' } }, created_at: '2026-01-01T00:00:02Z' },
      { id: 5, source: 'agent', kind: 'permission_request', payload: { permission_id: 'permission-a', tool_call: { toolCallId: 'tool-a', title: 'Read protected file' }, options: [{ optionId: 'allow-once', name: 'Allow once', kind: 'allow_once' }] }, created_at: '2026-01-01T00:00:02Z' },
    ],
    'session-b': [
      { id: 1, source: 'user', kind: 'prompt', payload: { client_id: 'turn-b', message_id: 'user-b', text: 'Earlier B' }, created_at: '2026-01-01T00:00:00Z' },
      { id: 2, source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', acp_session_id: 'native-b', client_id: 'turn-b', messageId: 'assistant-b', content: { type: 'text', text: 'Answer B' } }, created_at: '2026-01-01T00:00:01Z' },
    ],
  }
  const requests: { path: string; method: string; body?: Record<string, unknown> }[] = []
  const runStates: boolean[] = []
  globalThis.EventSource = FakeEventSource as unknown as typeof EventSource
  globalThis.fetch = async (input, init = {}) => {
    const path = String(input)
    const method = init.method ?? 'GET'
    const body = typeof init.body === 'string' ? JSON.parse(init.body) as Record<string, unknown> : undefined
    requests.push({ path, method, body })
    if (path.endsWith('/sessions') && method === 'POST') return jsonResponse({ id: 'session-created' })
    if (path.endsWith('/sessions')) return jsonResponse([
      { id: 'session-a', agent: 'mock', title: 'A', native_session_id: 'native-a' },
      { id: 'session-b', agent: 'mock', title: 'B', native_session_id: 'native-b' },
    ])
    if (path.includes('/events?after=')) {
      const after = Number(new URL(`http://studio.local${path}`).searchParams.get('after'))
      const id = path.includes('/session-a/') ? 'session-a' : 'session-b'
      return jsonResponse(sessionEvents[id].filter((event) => event.id > after))
    }
    if (/\/sessions\/session-[ab]$/.test(path)) {
      const id = path.split('/').at(-1)!
      return jsonResponse({ id, native_session_id: id === 'session-a' ? 'native-a' : 'native-b', is_generating: false, status: 'active' })
    }
    if (path.includes('/permissions/')) {
      sessionEvents['session-a'].push(
        { id: 6, source: 'agent', kind: 'permission_response', payload: { permission_id: 'permission-a', option_id: body?.option_id as string }, created_at: '2026-01-01T00:00:03Z' },
        { id: 7, source: 'agent', kind: 'tool_call_update', payload: { sessionUpdate: 'tool_call_update', acp_session_id: 'native-a', toolCallId: 'tool-a', status: 'completed', rawOutput: 'authorized' }, created_at: '2026-01-01T00:00:04Z' },
      )
      return jsonResponse({ status: 'decided' }, 202)
    }
    if (path.endsWith('/prompt')) return jsonResponse({ status: 'queued' }, 202)
    return jsonResponse({ detail: `Unexpected request: ${method} ${path}` }, 404)
  }

  try {
    const adapter = new HirakuAcpAdapter({
      projectId: 'project-1', agent: 'mock', workspace: '/tmp/project',
      session: { id: 'session-a', native_session_id: 'native-a' } as Session,
      onRunState: (running) => { runStates.push(running) },
    })
    const controller = new AcpThreadController({
      connection: { type: 'adapter', adapter },
      workspace: { cwd: '/tmp/project' },
    })
    try {
      await controller.connect()
      await controller.reloadSession('session-a')
      let state = controller.getState()
      assert.equal(state.activeSessionId, 'session-a')
      assert.equal(state.sessions['session-a']?.messages.length, 2, 'journal history is reduced into ACP native state')
      assert.equal(state.sessions['session-a']?.messages.filter((message) => message.role === 'user').length, 1, 'prompt event and native user echo become one message')
      assert.equal(projectAcpThreadMessages(state, 'session-a')[0]?.content
        .filter((part) => part.type === 'text').map((part) => part.type === 'text' ? part.text : '').join(''), 'Earlier A')
      assert.equal(state.sessions['session-a']?.permissions['tool-a']?.status, 'pending', 'pending permission is restored through the SDK handler')

      await controller.replyToPermission('session-a', 'tool-a', 'allow-once')
      assert.deepEqual(requests.find((request) => request.path.includes('/permissions/permission-a'))?.body, { option_id: 'allow-once' })

      await controller.selectSession('session-b')
      state = controller.getState()
      assert.equal(state.activeSessionId, 'session-b', 'Hiraku can externally select another session')
      assert.equal(state.sessions['session-b']?.messages.length, 2)
      const stream = FakeEventSource.instances.at(-1)!
      stream.emit(3, { source: 'workflow', kind: 'prompt', payload: { client_id: 'external-turn', message_id: 'external-user', text: 'Started elsewhere' }, created_at: '2026-01-01T00:00:04Z' })
      stream.emit(4, { source: 'agent', kind: 'user_message_chunk', payload: { sessionUpdate: 'user_message_chunk', acp_session_id: 'native-b', client_id: 'external-turn', messageId: 'external-user', content: { type: 'text', text: 'Started elsewhere' } }, created_at: '2026-01-01T00:00:04Z' })
      stream.emit(5, { source: 'agent', kind: 'agent_message_chunk', payload: { sessionUpdate: 'agent_message_chunk', acp_session_id: 'native-b', client_id: 'external-turn', messageId: 'external-answer', content: { type: 'text', text: 'External answer' } }, created_at: '2026-01-01T00:00:05Z' })
      stream.emit(6, { source: 'agent', kind: 'prompt_complete', payload: { client_id: 'external-turn', outcome: 'completed', stop_reason: 'end_turn' }, created_at: '2026-01-01T00:00:06Z' })
      await new Promise<void>((resolve) => setImmediate(resolve))
      state = controller.getState()
      assert.equal(state.sessions['session-b']?.messages.length, 4, 'live events from externally initiated execution enter ACP state')
      assert.equal(state.sessions['session-b']?.messages.filter((message) => message.role === 'user').length, 2, 'live native echo does not duplicate its synthetic prompt')
      assert.equal(requests.filter((request) => request.path.endsWith('/prompt')).length, 0, 'external execution is observed without prompt resubmission')

      await controller.reloadSession('session-a')
      state = controller.getState()
      assert.equal(state.activeSessionId, 'session-a', 'switching back restores the selected ACP session')
      assert.ok(state.sessions['session-a']?.messages.some((message) => message.id === 'assistant-a'))
      assert.equal(state.sessions['session-a']?.tools['tool-a']?.value.status, 'completed', 'native tool state is replayed after switching back')
      assert.equal(await controller.createSession(), 'session-created', 'ACP session creation is delegated to Hiraku')
      assert.ok(requests.some((request) => request.method === 'POST' && request.path.endsWith('/sessions')))
    } finally {
      controller.dispose()
    }
  } finally {
    globalThis.fetch = previousFetch
    globalThis.EventSource = previousEventSource
    FakeEventSource.instances = []
  }
})
