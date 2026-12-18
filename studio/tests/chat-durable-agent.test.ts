import assert from 'node:assert/strict'
import test from 'node:test'
import { DurableHttpAgent, durableSessionHistory } from '../src/features/chat/durable-agent.ts'

test('history adapter loads stable server message IDs and marks active runs for resume', async () => {
  const calls: string[] = []
  const agent = new DurableHttpAgent({
    threadId: 'session-1',
    baseUrl: '/api/v1/projects/project-1/sessions/session-1',
    fetch: async (url) => {
      calls.push(url)
      return Response.json({
        id: 'session-1',
        messages: [{ id: 'message-1', role: 'user', content: 'Continue' }],
        running: true,
        runId: 'run-1',
      })
    },
  })

  const history = await durableSessionHistory(agent).load()
  assert.equal(history.unstable_resume, true)
  assert.equal(history.messages[0]?.message.id, 'message-1')
  assert.equal(calls[0], '/api/v1/projects/project-1/sessions/session-1/agui/thread')
})

test('detaching a durable run only closes the connection', async () => {
  const calls: string[] = []
  const agent = new DurableHttpAgent({
    threadId: 'session-1',
    baseUrl: '/api/v1/projects/project-1/sessions/session-1',
    fetch: async (url) => {
      calls.push(url)
      return new Response(null, { status: 202 })
    },
  })
  ;(agent as unknown as { runId: string }).runId = 'run-1'

  await agent.detachActiveRun()

  assert.deepEqual(calls, [])
})

test('explicit abort targets the active durable prompt ID', async () => {
  let requestUrl = ''
  let requestInit: RequestInit | undefined
  const agent = new DurableHttpAgent({
    threadId: 'session-1',
    baseUrl: '/api/v1/projects/project-1/sessions/session-1',
    fetch: async (url, init) => {
      requestUrl = url
      requestInit = init
      return new Response(null, { status: 202 })
    },
  })
  ;(agent as unknown as { runId: string }).runId = 'run-2'

  agent.abortRun()
  await Promise.resolve()

  assert.equal(
    requestUrl,
    '/api/v1/projects/project-1/sessions/session-1/prompt/cancel',
  )
  assert.equal(requestInit?.method, 'POST')
  assert.equal(requestInit?.body, JSON.stringify({ client_id: 'run-2' }))
})
