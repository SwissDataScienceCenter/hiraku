export type RecordItem = {
  id: string; title?: string; type: string; description?: string; status: string
  tags?: string[]; markdown: string; revision: number; updated_at: string
  parent_id?: string | null; related_to?: string[]
}
export type AgentAvailability = { name: string; registered: boolean; status: 'installed' | 'configured' | 'launchable' | 'unavailable'; source: string | null; reason: string | null }
export type LocalRuntime = { id: string; name: string; online: boolean; agents: Record<string, AgentAvailability['status']>; agent_details: Record<string, AgentAvailability>; enabled_agents: Record<string, boolean> }
export type Session = {
  id: string; project_id: string; agent: string; title: string; objective: string; status: string; created_at: string; updated_at: string
  waiting_for_input?: boolean; is_generating?: boolean
  event_cursor?: number; active_prompt_ids?: string[]
  native_session_id?: string | null
  worktree_path?: string | null; parent_session_id?: string | null
}
export type SessionArtifact = {
  path: string; name: string; kind: 'image' | 'table' | 'data' | 'document'
  size: number; updated_at: string
}
export type ResearchChat = {
  id: string; title: string; objective: string
  created_at: string; updated_at: string; sessions: Session[]; native_subagent_count?: number
}
export type ChatPromptAttachment = {
  id: string; name: string; type: 'image' | 'document' | 'file'; content_type?: string
  content: ({ type: 'text'; text: string } | { type: 'image' | 'file'; data: string; mime_type: string })[]
}

export type WorkflowExecution = {
  id: string; project_id: string; name: string; objective: string; status: string
  started_at: string; completed_at?: string | null; updated_at: string
  process_id: number; host_id: string
  participating_agents?: { id: string; title: string; agent: string }[]
}
export type WorkflowTask = {
  id: number; task_id: string; namespace: string[]; node_name: string; status: string
  input?: unknown; output?: unknown; error?: string | null
  session_id?: string | null; turn_id?: string | null
  started_at?: string | null; completed_at?: string | null
}
