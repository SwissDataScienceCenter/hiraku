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

export function isPermissionRequest(event: SessionEvent): event is SessionEvent & { payload: SessionEventPayload & { permission_id: string } } {
  return event.kind === 'permission_request' && typeof event.payload.permission_id === 'string'
}

export function isElicitationRequest(event: SessionEvent): event is SessionEvent & { payload: SessionEventPayload & { elicitation_id: string; request_id: string } } {
  return event.kind === 'elicitation_request'
    && typeof event.payload.elicitation_id === 'string'
    && typeof event.payload.request_id === 'string'
}
