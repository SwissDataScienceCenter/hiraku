export type AcpToolDetails = {
  name?: unknown
  title?: unknown
  kind?: unknown
  status?: unknown
  content?: unknown
  rawInput?: unknown
  rawOutput?: unknown
  rawNotifications?: unknown
}

export type ToolDisplay = {
  name: string
  title?: string
  kind: string
  status?: string
  input?: unknown
  output?: unknown
  content?: unknown
}

const GENERIC_TOOL_NAME = /^acp:(?:other|[a-z_]+)$/i
const TOOL_LABELS: Record<string, string> = {
  execute: 'Ran command', read: 'Read file', write: 'Updated file', edit: 'Edited file',
  search: 'Searched project', fetch: 'Fetched resource', delete: 'Deleted item',
  think: 'Reasoned', switch_mode: 'Changed mode',
  record_list: 'Listed research records', record_show: 'Read research record',
  runs: 'Queried experiment runs', job_status: 'Checked job status', job_logs: 'Read job logs',
  project_info: 'Inspected project settings',
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined
}

export function describeToolCall(part: {
  toolName: string
  args?: unknown
  result?: unknown
  artifact?: unknown
  status?: { type: string }
}): ToolDisplay {
  const acp = record(record(part.artifact)?.acp) as AcpToolDetails | undefined
  const notifications = Array.isArray(acp?.rawNotifications) ? acp.rawNotifications : []
  const nativeName = [...notifications].reverse().map((notification) => {
    const update = record(record(notification)?.update)
    return typeof update?.name === 'string' ? update.name : undefined
  }).find(Boolean)
  const nativeTitle = typeof acp?.title === 'string' ? acp.title : undefined
  const title = nativeTitle && !GENERIC_TOOL_NAME.test(nativeTitle) ? nativeTitle : undefined
  const genericName = GENERIC_TOOL_NAME.test(part.toolName)
  const has = (key: keyof AcpToolDetails) => acp !== undefined && Object.hasOwn(acp, key)
  return {
    name: (typeof acp?.name === 'string' && !GENERIC_TOOL_NAME.test(acp.name) ? acp.name : undefined)
      ?? nativeName ?? (genericName ? title ?? part.toolName : part.toolName) ?? 'Tool call',
    ...(title && title !== nativeName ? { title } : {}),
    kind: typeof acp?.kind === 'string' ? acp.kind : 'other',
    status: typeof acp?.status === 'string' ? acp.status : part.status?.type,
    input: has('rawInput') ? acp?.rawInput : part.args,
    output: has('rawOutput') ? acp?.rawOutput : part.result,
    content: acp?.content,
  }
}

export function toolActivityLabel(name: string, kind: string): string {
  const key = name.replace(/^mcp__/, '').replace(/__/g, ' · ').replace(/_/g, ' ')
  const tail = key.split(/[./]/).at(-1) ?? key
  const normalized = tail.trim()
  if (!normalized || GENERIC_TOOL_NAME.test(normalized)) return TOOL_LABELS[kind] ?? 'Tool call'
  return TOOL_LABELS[normalized] ?? TOOL_LABELS[kind] ?? normalized
}

export function toolActivitySubject(input: unknown): string | undefined {
  const args = record(input)
  const subject = args?.command ?? args?.cmd ?? args?.path ?? args?.file_path ?? args?.filePath
  return typeof subject === 'string' && subject ? subject : undefined
}
