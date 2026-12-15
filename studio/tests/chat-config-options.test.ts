import assert from 'node:assert/strict'
import test from 'node:test'
import { isModeConfigOption, readSessionConfigOptions } from '../src/features/chat/config-options.ts'

test('reads ACP grouped model and effort choices with camelCase wire fields', () => {
  const options = readSessionConfigOptions({
    configOptions: [
      {
        id: 'model', name: 'Model', category: 'model', type: 'select',
        currentValue: 'openai/gpt-5',
        options: [{
          group: 'openai', name: 'OpenAI',
          options: [{ value: 'openai/gpt-5', name: 'GPT-5' }],
        }],
      },
      {
        id: 'effort', name: 'Effort', category: 'thought_level', type: 'select',
        currentValue: 'high',
        options: [{ value: 'high', name: 'High' }],
      },
    ],
  })

  assert.deepEqual(options?.[0].options, [{
    group: 'openai', name: 'OpenAI', options: [{ value: 'openai/gpt-5', name: 'GPT-5' }],
  }])
  assert.equal(options?.[0].currentValue, 'openai/gpt-5')
  assert.deepEqual(options?.[1].options, [{ value: 'high', name: 'High' }])
})

test('reads flat choices and snake_case fields from compatible ACP payloads', () => {
  const options = readSessionConfigOptions({ config_options: [{
    id: 'mode', name: 'Mode', category: 'mode', type: 'select',
    current_value: 'plan', options: [{ value: 'plan', name: 'Plan' }],
  }] })

  assert.equal(options?.[0].currentValue, 'plan')
  assert.deepEqual(options?.[0].options, [{ value: 'plan', name: 'Plan' }])
})

test('distinguishes an explicit empty options update from no options field', () => {
  assert.deepEqual(readSessionConfigOptions({ options: [] }), [])
  assert.equal(readSessionConfigOptions({ sessionUpdate: 'config_option_update' }), undefined)
})

test('model option IDs do not match the mode selector', () => {
  assert.equal(isModeConfigOption({ id: 'model', category: 'model' }), false)
  assert.equal(isModeConfigOption({ id: 'mode', category: null }), true)
  assert.equal(isModeConfigOption({ id: 'agent_mode', category: null }), true)
})
