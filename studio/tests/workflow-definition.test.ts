import assert from 'node:assert/strict'
import test from 'node:test'
import {
  connectWorkflowEdge,
  edgeId,
  missingWorkflowInputs,
  nextWorkflowId,
  reconnectWorkflowEdge,
  removeWorkflowEdges,
  removeWorkflowNodes,
  renameAgent,
  renameStep,
  type WorkflowDefinition,
} from '../src/features/workflows/definition.ts'

const definition: WorkflowDefinition = {
  version: 1,
  id: 'parallel',
  name: 'Parallel',
  inputs: {},
  agents: { writer: { agent: 'codex', title: 'Writer' } },
  steps: [
    { id: 'left', type: 'agent.invoke', agent: 'writer', prompt: 'Start' },
    { id: 'right', type: 'agent.invoke', agent: 'writer', prompt: 'Start' },
    { id: 'join', type: 'agent.invoke', agent: 'writer', prompt: '{{ steps.left.output }}' },
  ],
  connections: [{ from: 'left', to: 'join' }, { from: 'right', to: 'join' }],
  outputs: { result: '{{ steps.join.output }}' },
}

test('allocates a workflow step id that is not already in use', () => {
  assert.equal(nextWorkflowId('step', ['step-1', 'step-3']), 'step-4')
})

test('checks required run inputs against the validated definition', () => {
  const inputs: WorkflowDefinition['inputs'] = {
    objective: { type: 'text', required: true, description: '' },
    context: { type: 'text', required: false, description: '' },
  }
  assert.deepEqual(missingWorkflowInputs(inputs, {}), ['objective'])
  assert.deepEqual(missingWorkflowInputs(inputs, { objective: '  ' }), ['objective'])
  assert.deepEqual(missingWorkflowInputs(inputs, { objective: 'study' }), [])
})

test('renames a step in connections, prompts, and outputs', () => {
  const renamed = renameStep(definition, 'left', 'first')
  assert.equal(renamed.steps[0].id, 'first')
  assert.deepEqual(renamed.connections[0], { from: 'first', to: 'join' })
  assert.equal(renamed.steps[2].prompt, '{{ steps.first.output }}')
  assert.equal(renameStep(definition, 'left', 'right'), definition)
})

test('renames an agent and updates every step reference', () => {
  const renamed = renameAgent(definition, 'writer', 'reviewer')
  assert.ok('reviewer' in renamed.agents)
  assert.ok(renamed.steps.every((step) => step.agent === 'reviewer'))
  assert.equal(renameAgent(definition, 'writer', ''), definition)
})

test('connection edits preserve canonical explicit multi-source joins', () => {
  const connected = connectWorkflowEdge({ ...definition, connections: [] }, 'left', 'join')
  const joined = connectWorkflowEdge(connected, 'right', 'join')
  assert.deepEqual(joined.connections, [{ from: ['left', 'right'], to: 'join' }])
  const reduced = removeWorkflowEdges(joined, [edgeId('left', 'join')])
  assert.deepEqual(reduced.connections, [{ from: 'right', to: 'join' }])
})

test('node and edge deletion remove incident graph references', () => {
  assert.deepEqual(removeWorkflowNodes(definition, ['right']).connections, [{ from: 'left', to: 'join' }])
  assert.deepEqual(removeWorkflowEdges(definition, [edgeId('left', 'join')]).connections, [{ from: 'right', to: 'join' }])
})

test('edge reconnection updates the canonical connection', () => {
  const result = reconnectWorkflowEdge(definition, { id: edgeId('left', 'join'), source: 'left', target: 'join' }, 'right', 'left')
  assert.ok(result.connections.some((connection) => connection.from === 'right' && connection.to === 'left'))
})
