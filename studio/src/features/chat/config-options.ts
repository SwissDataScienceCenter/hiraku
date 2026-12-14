import type { SessionConfigChoice, SessionConfigGroup, SessionConfigOption } from './types'

type ConfigPayload = Record<string, unknown>

function record(value: unknown): value is ConfigPayload {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Read stored option events and native ACP config_option_update payloads. */
export function readSessionConfigOptions(payload: unknown): SessionConfigOption[] | undefined {
  if (!record(payload)) return undefined
  const raw = payload.options ?? payload.configOptions ?? payload.config_options
  if (!Array.isArray(raw)) return undefined

  return raw.flatMap((value): SessionConfigOption[] => {
    if (!record(value) || typeof value.id !== 'string' || typeof value.name !== 'string') return []
    const options: (SessionConfigChoice | SessionConfigGroup)[] = []
    if (Array.isArray(value.options)) {
      for (const option of value.options) {
        if (!record(option)) continue
        if (typeof option.group === 'string' && Array.isArray(option.options)) {
          const children: SessionConfigChoice[] = option.options.flatMap((child): SessionConfigChoice[] =>
            record(child) && typeof child.value === 'string' && typeof child.name === 'string'
              ? [{ value: child.value, name: child.name }]
              : [],
          )
          options.push({
            group: option.group,
            name: typeof option.name === 'string' ? option.name : option.group,
            options: children,
          })
        } else if (typeof option.value === 'string' && typeof option.name === 'string') {
          options.push({ value: option.value, name: option.name })
        }
      }
    }
    const currentValue = value.currentValue ?? value.current_value
    return [{
      id: value.id,
      name: value.name,
      category: typeof value.category === 'string' ? value.category : null,
      type: typeof value.type === 'string' ? value.type : undefined,
      currentValue: typeof currentValue === 'string' ? currentValue : String(currentValue ?? ''),
      options,
    }]
  })
}

export function isModeConfigOption(option: Pick<SessionConfigOption, 'id' | 'category'>): boolean {
  return option.category === 'mode' || /(^|[_-])mode($|[_-])/i.test(option.id)
}
