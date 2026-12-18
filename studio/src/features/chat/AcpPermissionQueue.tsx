import { useState } from 'react'
import { useAcpPermissions, useAcpSession } from '@hafbit/react-acp'
import { isPermissionRequest, permissionOptions, permissionResolution } from './event-projection'
import { PermissionRequestCard } from './PermissionRequestCard'
import type { SessionEvent } from './types'

export function AcpPermissionQueue({
  events,
  onError,
}: {
  events: SessionEvent[]
  onError: (message: string) => void
}) {
  const runtimeSession = useAcpSession()
  const { pending, reply } = useAcpPermissions()
  const [submitting, setSubmitting] = useState<Set<string>>(() => new Set())
  const requests = events.filter(isPermissionRequest)

  return <div className="permission-request-list" aria-label="Permission requests">
    {requests.map((event) => {
      const permissionId = event.payload.permission_id
      const toolCall = event.payload.tool_call && typeof event.payload.tool_call === 'object'
        ? event.payload.tool_call as Record<string, unknown>
        : {}
      const toolCallId = typeof toolCall.toolCallId === 'string' ? toolCall.toolCallId : undefined
      const record = toolCallId ? runtimeSession?.permissions[toolCallId] : undefined
      const isPending = record?.status === 'pending'
        || pending.some((item) => item.request.toolCall.toolCallId === toolCallId)
      const options = record?.request.options.map(({ optionId, name, kind }) => ({ optionId, name, kind }))
        ?? permissionOptions(event.payload)
      const selectedId = record?.response?.outcome.outcome === 'selected'
        ? record.response.outcome.optionId
        : undefined
      const selectedOption = options.find((option) => option.optionId === selectedId)
      const resolution = isPending
        ? 'pending'
        : record?.status === 'cancelled'
          ? 'cancelled'
          : selectedOption?.kind.startsWith('allow')
            ? 'allowed'
            : selectedOption?.kind.startsWith('reject')
              ? 'denied'
              : permissionResolution(events, permissionId)

      const select = async (optionId?: string) => {
        if (!toolCallId) return
        setSubmitting((current) => new Set(current).add(permissionId))
        try {
          await reply(toolCallId, optionId)
        } catch (problem) {
          onError(problem instanceof Error ? problem.message : 'Could not send permission decision')
        } finally {
          setSubmitting((current) => {
            const next = new Set(current)
            next.delete(permissionId)
            return next
          })
        }
      }

      const status = toolCallId ? runtimeSession?.tools[toolCallId]?.value.status : undefined
      const execution = status === 'completed' ? 'completed'
        : status === 'failed' ? 'failed' : status ? 'running' : 'unknown'

      // An accepted one-time permission is complete; the tool card carries the
      // operation's outcome, so keep no separate approval receipt in the chat.
      if (resolution === 'allowed') return null

      return <PermissionRequestCard
        key={permissionId}
        request={event}
        options={options}
        resolution={resolution}
        execution={execution}
        submitting={submitting.has(permissionId)}
        onSelect={(optionId) => void select(optionId)}
        onCancel={() => void select()}
      />
    })}
  </div>
}
