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
  const title = typeof acp?.title === 'string' ? acp.title : undefined
  const genericName = GENERIC_TOOL_NAME.test(part.toolName)
  const has = (key: keyof AcpToolDetails) => acp !== undefined && Object.hasOwn(acp, key)
  return {
    name: (typeof acp?.name === 'string' ? acp.name : undefined)
      ?? nativeName ?? (genericName ? title : part.toolName) ?? 'Tool call',
    ...(title && title !== nativeName ? { title } : {}),
    kind: typeof acp?.kind === 'string' ? acp.kind : 'other',
    status: typeof acp?.status === 'string' ? acp.status : part.status?.type,
    input: has('rawInput') ? acp?.rawInput : part.args,
    output: has('rawOutput') ? acp?.rawOutput : part.result,
    content: acp?.content,
  }
}
