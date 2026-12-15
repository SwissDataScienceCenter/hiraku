import type { Project } from '@/features/projects/types'
import type { LocalRuntime, RecordItem, ResearchChat, Session } from '@/types/studio'
import type { Job } from '@/features/projects/types'

export type ProjectRouteContext = {
  projects: Project[]
  project?: Project
  projectId: string
  records: RecordItem[]
  jobs: Job[]
  runtime: LocalRuntime | null
  sessions: Session[]
  chats: ResearchChat[]
  refreshProject: () => Promise<void>
  setError: (message: string) => void
  openProjectDialog: () => void
}
