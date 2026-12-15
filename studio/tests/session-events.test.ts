import assert from 'node:assert/strict'
import test from 'node:test'
import { isElicitationRequest, isPermissionRequest, permissionResolution, permissionOptions } from '../src/features/chat/event-projection.ts'
import type { SessionEvent } from '../src/features/chat/types.ts'

// Session replay, event ordering and deduplication are exercised at the adapter boundary.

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
  assert.equal(permissionResolution([request, decision, completed], 'p1'), 'allowed')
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
