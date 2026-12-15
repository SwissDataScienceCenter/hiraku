import assert from 'node:assert/strict'
import test from 'node:test'
import { chatPath, projectPath, recordPath, sectionPath } from '../src/lib/routes.ts'

test('project navigation preserves deep record and chat URLs', () => {
  assert.equal(projectPath('project one'), '/projects/project%20one')
  assert.equal(recordPath('project one', 'nested/results/run 1'), '/projects/project%20one/records/nested/results/run%201')
  assert.equal(chatPath('p', 'chat id', 'session/child'), '/projects/p/chats/chat%20id?session=session%2Fchild')
  assert.equal(sectionPath('p', 'Chats'), '/projects/p/chats')
  assert.equal(sectionPath('p', 'Workflows'), '/projects/p/workflows')
})
