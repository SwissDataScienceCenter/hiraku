export type RecordItem = {
  id: string; title?: string; type: string; description?: string; status: string
  tags?: string[]; markdown: string; revision: number; updated_at: string
  parent_id?: string | null; related_to?: string[]
}
export type Runner = { id: string; name: string; capabilities: string[]; online: boolean }
export type Session = {
  id: string; agent: string; runner_id: string; status: string; created_at: string
  native_session_id?: string | null
  worktree_path?: string | null; parent_session_id?: string | null; task?: string | null
}
export type ResearchChat = {
  id: string; title: string; objective: string; primary_session_id: string | null
  created_at: string; updated_at: string; sessions: Session[]; native_subagent_count?: number
}
