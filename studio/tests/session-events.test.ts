import assert from 'node:assert/strict'
import test from 'node:test'
import {
  appendSessionEvent,
  isElicitationRequest,
  isPermissionRequest,
  permissionResolution,
  permissionOptions,
  replaySessionEvents,
  toolExecutionState,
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

test('native permission option identifiers and all ACP option kinds are preserved', () => {
  const request: SessionEvent = {
    id: 1, source: 'acp', kind: 'permission_request',
    payload: { permission_id: 'p1', options: [
      { optionId: 'once', name: 'Allow once', kind: 'allow_once' },
      { optionId: 'always', name: 'Allow always', kind: 'allow_always' },
      { optionId: 'reject', name: 'Reject once', kind: 'reject_once' },
      { optionId: 'reject-always', name: 'Reject always', kind: 'reject_always' },
    ] },
  }
  assert.deepEqual(permissionOptions(request.payload).map(({ optionId, kind }) => [optionId, kind]), [
    ['once', 'allow_once'], ['always', 'allow_always'],
    ['reject', 'reject_once'], ['reject-always', 'reject_always'],
  ])
})

test('Antigravity permission request keeps its native once-only options', () => {
  const request: SessionEvent = {
    id: 1, source: 'acp', kind: 'permission_request',
    payload: { permission_id: 'antigravity-p1', options: [
      { optionId: 'allow', name: 'Allow', kind: 'allow_once' },
      { optionId: 'deny', name: 'Deny', kind: 'reject_once' },
    ] },
  }
  assert.deepEqual(permissionOptions(request.payload), [
    { optionId: 'allow', name: 'Allow', kind: 'allow_once' },
    { optionId: 'deny', name: 'Deny', kind: 'reject_once' },
  ])
})

test('permission resolution is separate from tool completion and survives history replay', () => {
  const request: SessionEvent = {
    id: 1, source: 'acp', kind: 'permission_request',
    payload: { permission_id: 'p1', tool_call: { toolCallId: 'tool-1' }, options: [
      { optionId: 'grant', name: 'Allow', kind: 'allow_once' },
      { optionId: 'deny', name: 'Deny', kind: 'reject_once' },
    ] },
  }
  const decision: SessionEvent = {
    id: 2, source: 'user', kind: 'permission_response',
    payload: { permission_id: 'p1', option_id: 'grant' },
  }
  const completed: SessionEvent = {
    id: 3, source: 'acp', kind: 'tool_call_update',
    payload: { toolCallId: 'tool-1', status: 'completed' },
  }
  assert.equal(permissionResolution([request], 'p1'), 'pending')
  assert.equal(permissionResolution([request, decision], 'p1'), 'allowed')
  assert.equal(toolExecutionState([request, decision], 'tool-1'), 'unknown')
  assert.equal(toolExecutionState([request, decision, completed], 'tool-1'), 'completed')
  const replayed = replaySessionEvents([request, decision, completed])
  assert.equal(permissionResolution(replayed.events, 'p1'), 'allowed')
  assert.equal(toolExecutionState(replayed.events, 'tool-1'), 'completed')
})

test('denied, cancelled, optimistic, and simultaneous permission requests remain distinct', () => {
  const options = [
    { optionId: 'allow', name: 'Allow', kind: 'allow_once' },
    { optionId: 'deny', name: 'Deny', kind: 'reject_once' },
  ]
  const requests: SessionEvent[] = ['p1', 'p2', 'p3'].map((permission_id, index) => ({
    id: index + 1, source: 'acp', kind: 'permission_request',
    payload: { permission_id, options },
  }))
  const responses: SessionEvent[] = [
    { id: 4, source: 'user', kind: 'permission_response', payload: { permission_id: 'p1', option_id: 'deny' } },
    { id: 5, source: 'user', kind: 'permission_response', payload: { permission_id: 'p2', cancel: true } },
  ]
  const history = [...requests, ...responses]
  assert.equal(permissionResolution(history, 'p1'), 'denied')
  assert.equal(permissionResolution(history, 'p2'), 'cancelled')
  assert.equal(permissionResolution(history, 'p3'), 'pending')
  assert.equal(permissionResolution(requests, 'p3', 'allow'), 'allowed')
})
