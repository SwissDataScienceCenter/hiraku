import assert from 'node:assert/strict'
import test from 'node:test'
import { QueryClient } from '@tanstack/react-query'
import { projectKeys } from '../src/features/projects/keys.ts'

test('project resource query keys are isolated by project identity', () => {
  const alpha = projectKeys.detail('alpha')
  const beta = projectKeys.detail('beta')
  assert.notDeepEqual(alpha, beta)
  assert.deepEqual(projectKeys.records('alpha'), ['projects', 'alpha', 'records'])
  assert.deepEqual(projectKeys.sessions('beta'), ['projects', 'beta', 'sessions'])
  assert.deepEqual(projectKeys.jobs('alpha'), ['projects', 'alpha', 'jobs'])
})

test('project query cache does not expose one project data under another identity', () => {
  const client = new QueryClient()
  client.setQueryData(projectKeys.records('alpha'), [{ id: 'alpha-record' }])

  assert.equal(client.getQueryData(projectKeys.records('beta')), undefined)
  assert.deepEqual(client.getQueryData(projectKeys.records('alpha')), [{ id: 'alpha-record' }])
})

test('canceling a project query aborts its pending request', async () => {
  const client = new QueryClient()
  let requestSignal: AbortSignal | undefined
  const pending = client.fetchQuery({
    queryKey: projectKeys.sessions('alpha'),
    queryFn: ({ signal }) => {
      requestSignal = signal
      return new Promise<never>(() => undefined)
    },
  }).catch(() => undefined)

  await Promise.resolve()
  await client.cancelQueries({ queryKey: projectKeys.sessions('alpha') })
  await pending

  assert.equal(requestSignal?.aborted, true)
})
