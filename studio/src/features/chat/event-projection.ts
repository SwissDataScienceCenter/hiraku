import type { ACPPermissionOption, SessionEvent, SessionEventPayload } from './types'

export function permissionOptions(payload: SessionEventPayload): ACPPermissionOption[] {
  return (payload.options ?? []).filter((option): option is ACPPermissionOption => {
    if (!option || typeof option !== 'object') return false
    const value = option as Partial<ACPPermissionOption>
    return typeof value.optionId === 'string' && typeof value.name === 'string'
      && ['allow_once', 'allow_always', 'reject_once', 'reject_always'].includes(value.kind ?? '')
  })
}

export type PermissionResolution = 'pending' | 'allowed' | 'denied' | 'cancelled'
export type ToolExecutionState = 'unknown' | 'running' | 'completed' | 'failed'

export function permissionResolution(
  events: SessionEvent[],
  permissionId: string,
  optimisticOptionId?: string,
): PermissionResolution {
  const response = events.find((event) =>
    event.kind === 'permission_response' && event.payload.permission_id === permissionId,
  )?.payload
  if (!response && optimisticOptionId === undefined) return 'pending'
  if (response?.cancel === true || optimisticOptionId === 'cancelled') return 'cancelled'
  const request = events.find((event) =>
    isPermissionRequest(event) && event.payload.permission_id === permissionId,
  )
  const selected = request && permissionOptions(request.payload).find((option) =>
    option.optionId === (optimisticOptionId ?? response?.option_id),
  )
  if (selected?.kind.startsWith('allow')) return 'allowed'
  if (selected?.kind.startsWith('reject')) return 'denied'
  return 'pending'
}

export function toolExecutionState(
  events: SessionEvent[],
  toolCallId?: string,
): ToolExecutionState {
  if (!toolCallId) return 'unknown'
  const latest = [...events].reverse().find((event) => {
    if (!['tool_call', 'tool_call_update'].includes(event.kind)) return false
    const call = event.payload.toolCall && typeof event.payload.toolCall === 'object'
      ? event.payload.toolCall as Record<string, unknown>
      : event.payload
    return call.toolCallId === toolCallId && typeof call.status === 'string'
  })
  if (!latest) return 'unknown'
  const call = latest.payload.toolCall && typeof latest.payload.toolCall === 'object'
    ? latest.payload.toolCall as Record<string, unknown>
    : latest.payload
  if (call.status === 'completed') return 'completed'
  if (call.status === 'failed') return 'failed'
  return 'running'
}

export function isPermissionRequest(event: SessionEvent): event is SessionEvent & { payload: SessionEventPayload & { permission_id: string } } {
  return event.kind === 'permission_request' && typeof event.payload.permission_id === 'string'
}

export function isElicitationRequest(event: SessionEvent): event is SessionEvent & { payload: SessionEventPayload & { elicitation_id: string; request_id: string } } {
  return event.kind === 'elicitation_request'
    && typeof event.payload.elicitation_id === 'string'
    && typeof event.payload.request_id === 'string'
}

export type ReplayedSessionEvents = {
  events: SessionEvent[]
  cursor: number
  pendingPromptIds: Set<string>
  promptStartedAt: Map<string, Date>
  isGenerating: boolean
}

export function replaySessionEvents(events: SessionEvent[], initiallyGenerating?: boolean): ReplayedSessionEvents {
  const ordered = [...new Map(events.map((event) => [event.id, event])).values()].sort((left, right) => left.id - right.id)
  const pendingPromptIds = new Set<string>()
  const promptStartedAt = new Map<string, Date>()
  for (const event of ordered) {
    const clientId = event.payload.client_id
    if (!clientId) continue
    if (event.kind === 'prompt') {
      pendingPromptIds.add(clientId)
      if (event.created_at) promptStartedAt.set(clientId, new Date(event.created_at))
    } else if (['prompt_complete', 'error'].includes(event.kind)) {
      pendingPromptIds.delete(clientId)
    }
  }
  return {
    events: ordered,
    cursor: ordered.at(-1)?.id ?? 0,
    pendingPromptIds,
    promptStartedAt,
    isGenerating: initiallyGenerating ?? pendingPromptIds.size > 0,
  }
}

export function appendSessionEvent(events: SessionEvent[], event: SessionEvent) {
  if (events.some((current) => current.id === event.id)) return events
  return [...events, event].sort((left, right) => left.id - right.id)
}
