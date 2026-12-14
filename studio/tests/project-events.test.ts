import assert from 'node:assert/strict'
import test from 'node:test'
import { projectEventQueryKeys } from '../src/features/projects/event-invalidation.ts'

test('project events invalidate only their matching project resources', () => {
  assert.deepEqual(projectEventQueryKeys('alpha', 'job.updated'), [['projects', 'alpha', 'jobs']])
  assert.deepEqual(projectEventQueryKeys('alpha', 'session.queued'), [['projects', 'alpha', 'sessions']])
  assert.deepEqual(projectEventQueryKeys('alpha', 'record.updated'), [['projects', 'alpha', 'records']])
  assert.deepEqual(projectEventQueryKeys('alpha', 'workflow.started'), [['projects', 'alpha', 'workflows', 'executions']])
  assert.deepEqual(projectEventQueryKeys('alpha', 'workflow.task'), [])
  assert.deepEqual(projectEventQueryKeys('alpha', 'session.event_chunk'), [])
  assert.deepEqual(projectEventQueryKeys('alpha', 'unknown.event'), [])
  assert.notDeepEqual(projectEventQueryKeys('alpha', 'job.updated'), [['projects', 'beta', 'jobs']])
})
