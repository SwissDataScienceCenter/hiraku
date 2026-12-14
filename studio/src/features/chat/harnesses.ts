import type { LocalRuntime } from '@/types/studio'

export function selectableHarnesses(runtime?: LocalRuntime | null) {
  return Object.entries(runtime?.agent_details ?? {})
    .filter(([agent, detail]) => detail.status !== 'unavailable' && runtime?.enabled_agents[agent])
    .map(([agent]) => agent)
    .sort((left, right) => left.localeCompare(right))
}

export function chooseHarness(
  available: string[],
  preferred: string | null,
  details?: LocalRuntime['agent_details'],
) {
  if (preferred && available.includes(preferred)) return preferred
  return [...available].sort((left, right) => {
    const rank = (agent: string) => details?.[agent]?.status === 'launchable' ? 1 : 0
    return rank(left) - rank(right) || left.localeCompare(right)
  })[0] ?? ''
}
