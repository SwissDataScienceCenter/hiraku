export type RecordItem = {
  id: string; title?: string; type: string; description?: string; status: string
  tags?: string[]; markdown: string; revision: number; updated_at: string
  parent_id?: string | null; related_to?: string[]
}
export type LocalRuntime = { id: string; name: string; capabilities: string[]; online: boolean; agents: Record<string, 'installed' | 'launchable' | 'unavailable'>; enabled_agents: Record<string, boolean> }
export type Session = {
  id: string; project_id: string; agent: string; status: string; created_at: string
  waiting_for_input?: boolean
  native_session_id?: string | null
  worktree_path?: string | null; parent_session_id?: string | null; task?: string | null
}
export type SessionArtifact = {
  path: string; name: string; kind: 'image' | 'table' | 'data' | 'document'
  size: number; updated_at: string
}
export type ResearchChat = {
  id: string; title: string; objective: string; primary_session_id: string | null
  created_at: string; updated_at: string; sessions: Session[]; native_subagent_count?: number
}
export type ChatPromptAttachment = {
  id: string; name: string; type: 'image' | 'document' | 'file'; content_type?: string
  content: ({ type: 'text'; text: string } | { type: 'image' | 'file'; data: string; mime_type: string })[]
}
