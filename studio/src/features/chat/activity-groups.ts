import { groupPartByType } from '@assistant-ui/react'

export const chatGroupBy = groupPartByType({
  reasoning: ['group-chainOfThought', 'group-reasoning'],
  'tool-call': ['group-chainOfThought', 'group-tool'],
  'standalone-tool-call': [],
})

export function isActivityRunning(isRunning: boolean, status: string | undefined) {
  return isRunning && status === 'running'
}

export function activityLabel(count: number, active: boolean, failed: boolean) {
  const actions = `${count} ${count === 1 ? 'action' : 'actions'}`
  return active ? `In progress · ${actions}`
    : failed ? `Activity · ${actions}, some need review` : `Activity · ${actions}`
}
