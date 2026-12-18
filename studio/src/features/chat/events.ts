import { HttpAgent } from '@ag-ui/client'
import type { SessionEvent } from './types'

export function subscribeSessionEvents(
  projectId: string,
  sessionId: string,
  onEvent: (event: SessionEvent) => void,
  after = 0,
) {
  const agent = new HttpAgent({
    threadId: sessionId,
    initialState: { hiraku: { operation: 'subscribe', after } },
    url: `/api/v1/projects/${encodeURIComponent(projectId)}/sessions/${encodeURIComponent(sessionId)}/agui`,
  })
  const subscription = agent.subscribe({
    onCustomEvent({ event }) {
      if (event.name !== 'hiraku.session_event') return
      onEvent(event.value as SessionEvent)
    },
  })
  void agent.runAgent().catch(() => undefined)
  return () => {
    subscription.unsubscribe()
    agent.abortRun()
  }
}
