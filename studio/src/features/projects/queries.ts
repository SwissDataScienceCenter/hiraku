import { useCallback } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import type { LocalRuntime, RecordItem, Session } from '@/types/studio'
import type { Job, Project } from './types'
import { projectKeys } from './keys'
export { projectKeys } from './keys'

export function useProjectsQuery() {
  return useQuery({
    queryKey: projectKeys.list(),
    queryFn: ({ signal }) => api<Project[]>('/api/v1/projects', { signal }),
    staleTime: 30_000,
  })
}

function hasActiveJobs(jobs: Job[] | undefined) {
  return jobs?.some((job) => ['queued', 'dispatched', 'active', 'running'].includes(job.state.toLowerCase())) ?? false
}

function hasActiveSessions(sessions: Session[] | undefined) {
  return sessions?.some((session) => ['queued', 'starting', 'active', 'running', 'cancel_requested'].includes(session.status)) ?? false
}

export function useProjectQueries(projectId: string, enabled: boolean) {
  const client = useQueryClient()
  const refresh = useCallback(() => client.invalidateQueries({ queryKey: projectKeys.detail(projectId) }), [client, projectId])
  const records = useQuery({
    queryKey: projectKeys.records(projectId),
    queryFn: ({ signal }) => api<RecordItem[]>(`/api/v1/projects/${projectId}/records`, { signal }),
    enabled,
    refetchInterval: 30_000,
  })
  const jobs = useQuery({
    queryKey: projectKeys.jobs(projectId),
    queryFn: ({ signal }) => api<Job[]>(`/api/v1/projects/${projectId}/jobs`, { signal }),
    enabled,
    refetchInterval: (query) => hasActiveJobs(query.state.data) ? 10_000 : 30_000,
  })
  const runtime = useQuery({
    queryKey: projectKeys.runtime(projectId),
    queryFn: ({ signal }) => api<LocalRuntime>(`/api/v1/projects/${projectId}/runtime`, { signal }),
    enabled,
    staleTime: 60_000,
  })
  const sessions = useQuery({
    queryKey: projectKeys.sessions(projectId),
    queryFn: ({ signal }) => api<Session[]>(`/api/v1/projects/${projectId}/sessions`, { signal }),
    enabled,
    refetchInterval: (query) => hasActiveSessions(query.state.data) ? 5_000 : 30_000,
  })

  return {
    records: records.data ?? [],
    jobs: jobs.data ?? [],
    runtime: runtime.data ?? null,
    sessions: sessions.data ?? [],
    isLoading: [records, jobs, runtime, sessions].some((query) => query.isLoading),
    hasError: [records, jobs, runtime, sessions].some((query) => query.isError),
    refresh,
  }
}
