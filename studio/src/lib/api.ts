export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body) headers.set('Content-Type', 'application/json')
  const response = await fetch(path, { ...init, credentials: 'include', headers })
  if (!response.ok) {
    const problem = await response.json().catch(() => null) as { detail?: string } | null
    throw new ApiError(problem?.detail ?? `${response.status} ${response.statusText}`, response.status)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}
