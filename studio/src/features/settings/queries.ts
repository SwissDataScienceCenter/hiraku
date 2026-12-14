import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import type { StudioSettings } from './types'

export const settingsKeys = {
  all: ['settings'] as const,
  studio: () => [...settingsKeys.all, 'studio'] as const,
}

export function useStudioSettingsQuery() {
  return useQuery({
    queryKey: settingsKeys.studio(),
    queryFn: ({ signal }) => api<StudioSettings>('/api/v1/settings', { signal }),
    staleTime: 60_000,
  })
}
