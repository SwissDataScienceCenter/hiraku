import type { LocalRuntime } from '@/types/studio'

export type SetupView = 'unavailable' | 'idle' | 'loading' | 'failed' | 'models' | 'default-model'

export function setupView(input: {
  available: boolean
  requested: boolean
  ready: boolean
  failed: boolean
  hasSelectableModels: boolean
}): SetupView {
  if (!input.available) return 'unavailable'
  if (input.failed) return 'failed'
  if (!input.ready) return input.requested ? 'loading' : 'idle'
  return input.hasSelectableModels ? 'models' : 'default-model'
}

export type PreparationRequest<T> = { key: string; promise: Promise<T> }

export function isCurrentSetup(active: boolean, currentKey: string, eventKey: string) {
  return active && currentKey === eventKey
}

export function reusePreparationRequest<T>(
  existing: PreparationRequest<T> | null,
  key: string,
  prepare: () => Promise<T>,
): PreparationRequest<T> {
  return existing?.key === key ? existing : { key, promise: prepare() }
}

export function harnessRailLabel(name: string, status?: LocalRuntime['agent_details'][string]['status']) {
  if (status === 'launchable') return `${name} (package manager)`
  if (status === 'configured') return `${name} (configured)`
  return name
}
