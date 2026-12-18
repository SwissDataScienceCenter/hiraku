import { HttpAgent } from '@ag-ui/client'
import { useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { projectEventQueryKeys } from './event-invalidation.ts'

export type ProjectEvent = {
  id: number
  kind: string
  payload: Record<string, unknown>
  created_at?: string
}

/** Subscribe to durable project changes through the official AG-UI client. */
export function subscribeProjectEvents(
  projectId: string,
  after: number,
  onEvent: (event: ProjectEvent) => void,
) {
  const agent = new HttpAgent({
    threadId: projectId,
    initialState: { after },
    url: `/api/v1/projects/${encodeURIComponent(projectId)}/events/agui`,
  })
  const subscription = agent.subscribe({
    onCustomEvent({ event }) {
      if (event.name !== 'hiraku.project_event') return
      const value = event.value as ProjectEvent
      if (value && Number.isSafeInteger(value.id)) onEvent(value)
    },
  })
  void agent.runAgent().catch(() => undefined)
  return () => {
    subscription.unsubscribe()
    agent.abortRun()
  }
}

export function useProjectEventInvalidation(projectId: string) {
  const client = useQueryClient()
  useEffect(() => {
    if (!projectId) return
    return subscribeProjectEvents(projectId, 0, (event) => {
      for (const queryKey of projectEventQueryKeys(projectId, event.kind)) {
        void client.invalidateQueries({ queryKey })
      }
    })
  }, [client, projectId])
}
