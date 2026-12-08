export default function SessionStatus({ status }: { status: string }) {
  const normalized = status.toLowerCase()
  const tone = ['cancel_requested', 'stopping'].includes(normalized)
    ? 'stopping'
    : ['completed', 'complete', 'finished'].includes(normalized)
    ? 'done'
    : ['failed', 'error', 'cancelled'].includes(normalized)
      ? 'failed'
      : ['queued', 'starting', 'active', 'running', 'cancel_requested'].includes(normalized)
        ? 'active'
        : 'idle'
  const label = ['cancel_requested', 'stopping'].includes(normalized) ? 'stopping' : status.replaceAll('_', ' ')
  return <span className={`session-status session-status-${tone}`}><i aria-hidden="true" />{label}</span>
}
