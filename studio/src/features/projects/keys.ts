export const projectKeys = {
  all: ['projects'] as const,
  list: () => [...projectKeys.all, 'list'] as const,
  detail: (projectId: string) => [...projectKeys.all, projectId] as const,
  records: (projectId: string) => [...projectKeys.detail(projectId), 'records'] as const,
  jobs: (projectId: string) => [...projectKeys.detail(projectId), 'jobs'] as const,
  runtime: (projectId: string) => [...projectKeys.detail(projectId), 'runtime'] as const,
  sessions: (projectId: string) => [...projectKeys.detail(projectId), 'sessions'] as const,
}
