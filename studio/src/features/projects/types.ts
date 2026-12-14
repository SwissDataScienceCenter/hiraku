import type { LocalRuntime, RecordItem, Session } from '@/types/studio'

export type Project = { id: string; name: string; path: string; created_at: string }
export type Section = 'Overview' | 'Records' | 'Chats' | 'Jobs' | 'Workflows' | 'Leaderboards' | 'Compute'
export type JobResult = { logs?: { stdout?: string | null; stderr?: string | null }; error?: string }
export type Job = {
  id: string
  record_id?: string
  executor: string
  command: string[]
  state: string
  result?: JobResult
  updated_at: string
}
export type ProjectData = {
  records: RecordItem[]
  jobs: Job[]
  runtime: LocalRuntime
  sessions: Session[]
}
