import assert from 'node:assert/strict'
import test from 'node:test'
import { permissionDisplay } from '../src/features/chat/permission-display.ts'

test('Antigravity MCP tool calls expose server, scientific operation, and arguments', () => {
  const displayed = permissionDisplay({
    name: 'call_mcp_tool',
    title: 'MCP Tool record_show',
    rawInput: {
      ServerName: 'hiraku',
      ToolName: 'record_show',
      Arguments: { record_id: 'records/example' },
    },
  })

  assert.equal(displayed.server, 'hiraku')
  assert.equal(displayed.name, 'record_show')
  assert.equal(displayed.fullName, 'hiraku/record_show')
  assert.equal(displayed.label, 'Read research record')
  assert.deepEqual(displayed.argumentsSummary, [['record_id', 'records/example']])
})

test('generic ACP tool calls keep their supplied title and redact secret argument summaries', () => {
  const displayed = permissionDisplay({
    name: 'tool_x',
    title: 'Run analysis',
    rawInput: { api_token: 'hidden', count: 3 },
  })
  assert.equal(displayed.label, 'Run analysis')
  assert.deepEqual(displayed.argumentsSummary, [['count', '3']])
})
