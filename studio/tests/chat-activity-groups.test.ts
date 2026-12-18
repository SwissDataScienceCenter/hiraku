import assert from 'node:assert/strict'
import { test } from 'node:test'
import { activityLabel, chatGroupBy, isActivityRunning } from '../src/features/chat/activity-groups.ts'

test('activity groups follow native part types and leave message content outside', () => {
  const group = (type: string) => chatGroupBy({ type } as Parameters<typeof chatGroupBy>[0])
  assert.deepEqual(group('reasoning'), ['group-chainOfThought', 'group-reasoning'])
  assert.deepEqual(group('tool-call'), ['group-chainOfThought', 'group-tool'])
  for (const type of ['text', 'image', 'file', 'data', 'indicator']) {
    assert.deepEqual(group(type), [])
  }
})

test('activity labels use singular and plural with a visible failure state', () => {
  assert.equal(activityLabel(1, false, false), 'Activity · 1 action')
  assert.equal(activityLabel(2, true, false), 'In progress · 2 actions')
  assert.equal(activityLabel(1, false, true), 'Activity · 1 action, some need review')
})

test('stale message status does not show active activity after the turn ends', () => {
  assert.equal(isActivityRunning(true, 'running'), true)
  assert.equal(isActivityRunning(false, 'running'), false)
  assert.equal(isActivityRunning(true, 'complete'), false)
})
