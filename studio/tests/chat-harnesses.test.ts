import assert from 'node:assert/strict'
import test from 'node:test'
import { chooseHarness, selectableHarnesses } from '../src/features/chat/harnesses.ts'
import type { LocalRuntime } from '../src/types/studio.ts'

const runtime: LocalRuntime = {
  id: 'local',
  name: 'This computer',
  online: true,
  capabilities: [],
  agents: { opencode: 'installed', codex: 'launchable', claude: 'unavailable' },
  agent_details: {
    opencode: { name: 'OpenCode', registered: true, status: 'installed', source: 'executable', reason: null },
    codex: { name: 'Codex', registered: true, status: 'launchable', source: 'package_manager', reason: 'Uses npm' },
    claude: { name: 'Claude Code', registered: true, status: 'unavailable', source: null, reason: 'Install the adapter' },
  },
  enabled_agents: { opencode: true, codex: false, claude: false },
}

test('chat harness selection uses discovered and project-enabled availability', () => {
  assert.deepEqual(selectableHarnesses(runtime), ['opencode'])
  assert.deepEqual(selectableHarnesses({ ...runtime, enabled_agents: { ...runtime.enabled_agents, codex: true } }), ['codex', 'opencode'])
})

test('a saved preference is preserved; default selection prefers installed harnesses', () => {
  assert.equal(chooseHarness(['codex', 'opencode'], 'opencode', runtime.agent_details), 'opencode')
  assert.equal(chooseHarness(['codex', 'opencode'], 'missing', runtime.agent_details), 'opencode')
  assert.equal(chooseHarness([], 'missing'), '')
})
