export default function StatusPill({ state }: { state: string }) {
  const normalized = state.toLowerCase()
  const tone = normalized.includes('complete') || normalized === 'ready' || normalized === 'online'
    ? 'success'
    : normalized.includes('fail') || normalized.includes('cancel') || normalized.includes('error')
      ? 'error'
      : normalized.includes('active') || normalized.includes('running') || normalized.includes('starting')
        ? 'running'
        : normalized.includes('wait') || normalized.includes('queue') || normalized.includes('pending')
          ? 'warning'
          : 'neutral'
  const label = state.replaceAll('_', ' ').toLowerCase()
  return <span className={`status-pill ${tone}`}><span aria-hidden="true" />{label}</span>
}
