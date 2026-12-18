import assert from 'node:assert/strict'
import test from 'node:test'
import { subscribeProjectEvents } from '../src/features/projects/events.ts'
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

test('project event subscriptions use HttpAgent and AG-UI custom events', async () => {
  const previousFetch = globalThis.fetch
  let requestUrl = ''
  let requestBody: Record<string, unknown> | undefined
  let resolveEvent: ((event: unknown) => void) | undefined
  const received = new Promise<unknown>((resolve) => { resolveEvent = resolve })
  globalThis.fetch = async (input, init) => {
    requestUrl = String(input)
    requestBody = JSON.parse(String(init?.body)) as Record<string, unknown>
    const runId = String(requestBody.runId)
    const frames = [
      { type: 'RUN_STARTED', threadId: 'alpha', runId },
      {
        type: 'CUSTOM', name: 'hiraku.project_event',
        value: { id: 8, kind: 'record.updated', payload: { record_id: 'paper' } },
      },
      { type: 'RUN_FINISHED', threadId: 'alpha', runId },
    ]
    return new Response(frames.map((frame) => `data: ${JSON.stringify(frame)}\n\n`).join(''), {
      status: 200,
      headers: { 'content-type': 'text/event-stream' },
    })
  }
  try {
    const unsubscribe = subscribeProjectEvents('alpha', 7, (event) => resolveEvent?.(event))
    const event = await Promise.race([
      received,
      new Promise((_, reject) => setTimeout(() => reject(new Error('AG-UI event timed out')), 1_000)),
    ]) as { id: number; kind: string; payload: { record_id: string } }
    unsubscribe()
    assert.match(requestUrl, /\/api\/v1\/projects\/alpha\/events\/agui$/)
    assert.deepEqual(requestBody?.state, { after: 7 })
    assert.deepEqual(event, { id: 8, kind: 'record.updated', payload: { record_id: 'paper' } })
  } finally {
    globalThis.fetch = previousFetch
  }
})
