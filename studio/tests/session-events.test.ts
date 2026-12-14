import assert from 'node:assert/strict'
import test from 'node:test'
import {
  appendSessionEvent,
  isElicitationRequest,
  isPermissionRequest,
  permissionOptions,
  replaySessionEvents,
} from '../src/features/chat/event-projection.ts'
import type { SessionEvent } from '../src/features/chat/types.ts'

function event(id: number, kind: string, clientId?: string, createdAt?: string): SessionEvent {
  return { id, source: 'acp', kind, payload: clientId ? { client_id: clientId } : {}, created_at: createdAt }
}

test('history replay orders and deduplicates events and reconstructs pending prompts', () => {
  const replayed = replaySessionEvents([
    event(4, 'prompt', 'pending', '2026-01-01T00:00:00Z'),
    event(3, 'prompt_complete', 'done'),
    event(2, 'prompt', 'done'),
    event(4, 'prompt', 'pending', '2026-01-01T00:00:00Z'),
  ])
  assert.deepEqual(replayed.events.map((item) => item.id), [2, 3, 4])
  assert.equal(replayed.cursor, 4)
  assert.deepEqual([...replayed.pendingPromptIds], ['pending'])
  assert.equal(replayed.isGenerating, true)
  assert.equal(replayed.promptStartedAt.get('pending')?.toISOString(), '2026-01-01T00:00:00.000Z')
})

test('replayed session state respects an authoritative generation flag', () => {
  assert.equal(replaySessionEvents([event(1, 'prompt', 'pending')], false).isGenerating, false)
  assert.equal(replaySessionEvents([], true).isGenerating, true)
})

test('live event append deduplicates repeated SSE IDs and keeps cursor order', () => {
  const first = event(3, 'agent_message_chunk')
  const initial = [event(1, 'prompt'), event(3, 'agent_message_chunk')]
  assert.deepEqual(appendSessionEvent(initial, event(2, 'tool_call')).map((item) => item.id), [1, 2, 3])
  assert.equal(appendSessionEvent(initial, first), initial)
})

test('permission and elicitation events are projected only with their required identifiers', () => {
  const permission: SessionEvent = {
    id: 1, source: 'acp', kind: 'permission_request',
    payload: { permission_id: 'p1', options: [
      { optionId: 'allow', name: 'Allow once', kind: 'allow_once' },
      { optionId: 'bad', name: 'Unknown', kind: 'maybe' },
    ] },
  }
  const elicitation: SessionEvent = {
    id: 2, source: 'acp', kind: 'elicitation_request',
    payload: { elicitation_id: 'e1', request_id: 'r1' },
  }
  assert.equal(isPermissionRequest(permission), true)
  assert.deepEqual(permissionOptions(permission.payload).map(({ optionId }) => optionId), ['allow'])
  assert.equal(isElicitationRequest(elicitation), true)
  assert.equal(isElicitationRequest({ ...elicitation, payload: { elicitation_id: 'e1' } }), false)
})
