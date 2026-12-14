import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import type { WorkflowExecution } from '@/types/studio'

export const workflowKeys = {
  all: (projectId: string) => ['projects', projectId, 'workflows'] as const,
  executions: (projectId: string) => [...workflowKeys.all(projectId), 'executions'] as const,
  definitions: (projectId: string) => [...workflowKeys.all(projectId), 'definitions'] as const,
  execution: (projectId: string, workflowId: string) => [...workflowKeys.all(projectId), 'execution', workflowId] as const,
}

export function useWorkflowsQuery(projectId: string, enabled = true) {
  return useQuery({
    queryKey: workflowKeys.executions(projectId),
    queryFn: ({ signal }) => api<{ items: WorkflowExecution[]; event_cursor: number }>(`/api/v1/projects/${projectId}/workflows`, { signal }),
    enabled,
    refetchInterval: (query) => query.state.data?.items.some((execution) => execution.status === 'running') ? 15_000 : false,
  })
}

export function useWorkflowDefinitionsQuery(projectId: string, enabled = true) {
  return useQuery({
    queryKey: workflowKeys.definitions(projectId),
    queryFn: ({ signal }) => api<{ id: string; name: string; error?: string | null }[]>(`/api/v1/projects/${projectId}/workflows/definitions`, { signal }),
    enabled,
    staleTime: 60_000,
  })
}
