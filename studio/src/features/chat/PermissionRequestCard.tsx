import { Check, Clock3, Shield, X } from 'lucide-react'
import type { ACPPermissionOption, SessionEvent } from './types'
import type { PermissionResolution } from './event-projection'
import { permissionDisplay } from './permission-display'

type ToolExecutionState = 'unknown' | 'running' | 'completed' | 'failed'

function resolutionLabel(resolution: PermissionResolution, execution: ToolExecutionState) {
  if (resolution === 'pending') return 'Waiting for a decision'
  if (resolution === 'denied') return 'Denied'
  if (resolution === 'cancelled') return 'Cancelled'
  if (execution === 'completed') return 'Allowed · operation completed'
  if (execution === 'failed') return 'Allowed · operation failed'
  if (execution === 'running') return 'Allowed · operation in progress'
  return 'Allowed · execution status not reported'
}

export function PermissionRequestCard({
  request,
  options,
  resolution,
  execution,
  submitting,
  onSelect,
  onCancel,
}: {
  request: SessionEvent
  options: ACPPermissionOption[]
  resolution: PermissionResolution
  execution: ToolExecutionState
  submitting: boolean
  onSelect: (optionId: string) => void
  onCancel: () => void
}) {
  const { fullName, label, server, argumentsSummary: summary } = permissionDisplay(request.payload.tool_call)
  const original = request.payload

  if (resolution !== 'pending') {
    return <details className="permission-activity-row">
      <summary>
        <span className={`permission-activity-icon ${resolution}`} aria-hidden="true">
          {resolution === 'allowed' ? <Check size={13} /> : resolution === 'denied' ? <X size={13} /> : <Clock3 size={13} />}
        </span>
        <span className="permission-activity-label">{label}</span>
        <span className="permission-activity-status">{resolutionLabel(resolution, execution)}</span>
      </summary>
      <div className="permission-activity-details">
        <p>{server ? `MCP server · ${server}` : fullName}</p>
        {summary.map(([key, value]) => <p key={key}><span>{key}</span> {value}</p>)}
        <details>
          <summary>Complete ACP request</summary>
          <pre>{JSON.stringify(original, null, 2)}</pre>
        </details>
      </div>
    </details>
  }

  return <section className="permission-pending-card" aria-label="Pending permission request" aria-live="polite">
    <header>
      <span className="permission-pending-icon"><Shield size={15} /></span>
      <span className="permission-pending-heading">
        <strong>{label}</strong>
        <span>{server ? `MCP server · ${server} · ${fullName}` : fullName}</span>
      </span>
      <span className="permission-pending-status">{submitting ? 'Submitting…' : 'Approval needed'}</span>
    </header>
    {summary.length > 0 && <div className="permission-argument-summary">
      {summary.map(([key, value]) => <span key={key}><strong>{key}</strong> {value}</span>)}
    </div>}
    <details className="permission-technical-details">
      <summary>Technical details</summary>
      <pre>{JSON.stringify(original, null, 2)}</pre>
    </details>
    <div className="permission-native-options" aria-label="ACP permission options">
      {options.map((option) => <button
        key={option.optionId}
        type="button"
        data-permission-kind={option.kind}
        title={`${option.kind} · ${option.optionId}`}
        disabled={submitting}
        onClick={() => onSelect(option.optionId)}
      >
        {option.name}<code>{option.optionId}</code>
      </button>)}
      {!options.length && <span>No native permission choices were provided.</span>}
      <button type="button" className="permission-cancel" disabled={submitting} onClick={onCancel}>
        Cancel request
      </button>
    </div>
  </section>
}
