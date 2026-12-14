const operationLabels: Record<string, string> = {
  project_info: 'View project settings',
  leaderboard_list: 'List leaderboards',
  record_list: 'List research records',
  record_show: 'Read research record',
  record_create: 'Create research record',
  record_update: 'Update research record',
  record_delete: 'Delete research record',
  job_submit: 'Submit computational job',
  job_list: 'List computational jobs',
  job_status: 'Check computational job status',
  job_logs: 'Read computational job logs',
  job_cancel: 'Cancel computational job',
  runs: 'List experiment runs',
}

function asRecord(value: unknown): Record<string, unknown> {
  if (typeof value === 'string') {
    try {
      const parsed: unknown = JSON.parse(value)
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
        ? parsed as Record<string, unknown>
        : {}
    } catch {
      return {}
    }
  }
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function readField(record: Record<string, unknown>, key: string): unknown {
  const entry = Object.entries(record).find(([name]) => name.toLowerCase() === key.toLowerCase())
  return entry?.[1]
}

export function permissionDisplay(toolCallValue: unknown) {
  const toolCall = asRecord(toolCallValue)
  const rawInput = asRecord(toolCall.rawInput ?? toolCall.arguments)
  const input = asRecord(readField(rawInput, 'arguments') ?? rawInput)
  const server = readField(toolCall, 'serverName') ?? readField(toolCall, 'server')
    ?? readField(rawInput, 'serverName') ?? readField(rawInput, 'server')
  const suppliedName = readField(rawInput, 'toolName') ?? toolCall.name ?? toolCall.title
  const rawName = String(suppliedName ?? 'Agent action')
  const match = rawName.match(/^(?:mcp__)?([^/]+?)(?:__|\/)([^/]+)$/i)
  const name = match?.[2] ?? rawName
  const mcpServer = typeof server === 'string' ? server : match?.[1] ?? ''
  const fullName = mcpServer ? `${mcpServer}/${name}` : name
  const label = operationLabels[name] ?? String(toolCall.title ?? name.replaceAll('_', ' '))
  const argumentsSummary = Object.entries(input)
    .filter(([key]) => !/token|secret|password|credential/i.test(key))
    .slice(0, 4)
    .map(([key, value]) => [key, typeof value === 'string' ? value : JSON.stringify(value) ?? String(value)])
  return { input, fullName, name, server: mcpServer, label, argumentsSummary }
}
