export function projectEventQueryKeys(projectId: string, kind: string) {
  const project = ['projects', projectId] as const
  if (['job.created', 'job.updated'].includes(kind)) return [[...project, 'jobs'] as const]
  if (['session.queued', 'session.updated'].includes(kind)) return [[...project, 'sessions'] as const]
  if (['record.updated', 'record.deleted'].includes(kind)) return [[...project, 'records'] as const]
  if (['workflow.started', 'workflow.completed', 'workflow.failed', 'workflow.interrupted'].includes(kind)) {
    return [[...project, 'workflows', 'executions'] as const]
  }
  return []
}
