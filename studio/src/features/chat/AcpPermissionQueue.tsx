import { useState } from 'react'
import { api } from '@/lib/api'
import { isPermissionRequest, permissionOptions, permissionResolution } from './event-projection'
import { PermissionRequestCard } from './PermissionRequestCard'
import type { SessionEvent } from './types'

export function AcpPermissionQueue({ events, base, onError }: {
  events: SessionEvent[]
  base: string
  onError: (message: string) => void
}) {
  const [submitting, setSubmitting] = useState<Set<string>>(() => new Set())
  const requests = events.filter(isPermissionRequest)

  return <div className="permission-request-list" aria-label="Permission requests">
    {requests.map((event) => {
      const permissionId = event.payload.permission_id
      const options = permissionOptions(event.payload)
      const resolution = permissionResolution(events, permissionId)
      const toolCallId = event.payload.tool_call && typeof event.payload.tool_call === 'object'
        ? (event.payload.tool_call as Record<string, unknown>).toolCallId
        : undefined
      const result = events.find((item) => item.kind === 'tool_call_update'
        && item.payload.toolCallId === toolCallId)?.payload
      const rawToolCall = result?.toolCall as Record<string, unknown> | undefined
      const status = String(rawToolCall?.status ?? '')
      const execution = status === 'completed' ? 'completed'
        : status === 'failed' ? 'failed' : status ? 'running' : 'unknown'

      async function select(optionId?: string) {
        setSubmitting((current) => new Set(current).add(permissionId))
        try {
          await api(`${base}/permissions/${encodeURIComponent(permissionId)}`, {
            method: 'POST',
            body: JSON.stringify(optionId ? { option_id: optionId } : { cancel: true }),
          })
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
