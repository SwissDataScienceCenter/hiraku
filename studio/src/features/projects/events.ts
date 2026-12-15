import { useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { projectEventQueryKeys } from './event-invalidation'

export function useProjectEventInvalidation(projectId: string) {
  const client = useQueryClient()
  useEffect(() => {
    if (!projectId) return
    const stream = new EventSource(`/api/v1/projects/${projectId}/events/stream`)
    stream.onmessage = (message) => {
      let event: { kind?: string }
      try {
        event = JSON.parse(message.data) as { kind?: string }
      } catch {
        return
      }
      if (!event.kind) return
      for (const queryKey of projectEventQueryKeys(projectId, event.kind)) {
        void client.invalidateQueries({ queryKey })
      }
    }
    return () => stream.close()
  }, [client, projectId])
}
