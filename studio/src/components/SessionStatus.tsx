export default function SessionStatus({ status, waitingForInput = false }: { status: string; waitingForInput?: boolean }) {
  const normalized = status.toLowerCase()
  const tone = waitingForInput
    ? 'waiting'
    : ['cancel_requested', 'stopping'].includes(normalized)
    ? 'stopping'
    : ['completed', 'complete', 'finished'].includes(normalized)
    ? 'done'
    : ['failed', 'error', 'cancelled', 'interrupted'].includes(normalized)
      ? 'failed'
      : ['queued', 'starting', 'active', 'running', 'cancel_requested'].includes(normalized)
        ? 'active'
        : 'idle'
  const label = waitingForInput ? 'waiting for input' : ['cancel_requested', 'stopping'].includes(normalized) ? 'stopping' : status.replaceAll('_', ' ')
  return <span className={`session-status session-status-${tone}`}><i aria-hidden="true" />{label}</span>
}
