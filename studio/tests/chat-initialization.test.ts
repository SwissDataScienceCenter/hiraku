import assert from 'node:assert/strict'
import test from 'node:test'
import { harnessRailLabel, isCurrentSetup, reusePreparationRequest, setupView } from '../src/features/chat/initialization.ts'

test('model configuration is idle until requested, then shows loading', () => {
  assert.equal(setupView({ available: true, requested: false, ready: false, failed: false, hasSelectableModels: false }), 'idle')
  assert.equal(setupView({ available: true, requested: true, ready: false, failed: false, hasSelectableModels: false }), 'loading')
})

test('negotiated model options populate the selector and missing options show the default model state', () => {
  assert.equal(setupView({ available: true, requested: true, ready: true, failed: false, hasSelectableModels: true }), 'models')
  assert.equal(setupView({ available: true, requested: true, ready: true, failed: false, hasSelectableModels: false }), 'default-model')
})

test('unavailable and failed initialization have distinct views', () => {
  assert.equal(setupView({ available: false, requested: false, ready: false, failed: false, hasSelectableModels: false }), 'unavailable')
  assert.equal(setupView({ available: true, requested: true, ready: false, failed: true, hasSelectableModels: false }), 'failed')
})

test('retry recovery returns from failure through loading to negotiated models', () => {
  assert.equal(setupView({ available: true, requested: true, ready: false, failed: true, hasSelectableModels: false }), 'failed')
  assert.equal(setupView({ available: true, requested: true, ready: false, failed: false, hasSelectableModels: false }), 'loading')
  assert.equal(setupView({ available: true, requested: true, ready: true, failed: false, hasSelectableModels: true }), 'models')
})

test('same-harness setup reuses the in-flight request and switching harness starts a new one', async () => {
  let calls = 0
  const prepare = () => {
    calls += 1
    return Promise.resolve(calls)
  }
  const antigravity = reusePreparationRequest(null, 'project:antigravity', prepare)
  const duplicate = reusePreparationRequest(antigravity, 'project:antigravity', prepare)
  const codex = reusePreparationRequest(duplicate, 'project:codex', prepare)

  assert.equal(duplicate, antigravity)
  assert.notEqual(codex, antigravity)
  assert.equal(calls, 2)
  assert.equal(await antigravity.promise, 1)
  assert.equal(await codex.promise, 2)
})

test('events from the previous harness are ignored after switching', () => {
  assert.equal(isCurrentSetup(true, 'project:codex', 'project:antigravity'), false)
  assert.equal(isCurrentSetup(false, 'project:codex', 'project:codex'), false)
  assert.equal(isCurrentSetup(true, 'project:codex', 'project:codex'), true)
})

test('package-manager launch options are labeled in the harness rail', () => {
  assert.equal(harnessRailLabel('Antigravity', 'installed'), 'Antigravity')
  assert.equal(harnessRailLabel('Codex', 'launchable'), 'Codex (package manager)')
})
