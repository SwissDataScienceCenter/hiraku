import type { ChatPromptAttachment } from '@/types/studio'

export type StoredChatMessage = {
  id: string
  role: 'user' | 'assistant'
  content: string
  client_id?: string | null
  session_id?: string | null
  created_at: string
}
export type PromptAttachment = ChatPromptAttachment
export type SessionContentPart = {
  type?: string
  text?: string
  content?: SessionContentPart | SessionContentPart[]
  data?: string
  mimeType?: string
  mime_type?: string
  uri?: string
  resource?: { blob?: string; mimeType?: string; uri?: string }
}
export type SessionEventPayload = {
  sessionUpdate?: string
  [key: string]: unknown
  client_id?: string
  stop_reason?: 'end_turn' | 'max_tokens' | 'max_turn_requests' | 'refusal' | 'cancelled' | string
  outcome?: 'completed' | 'cancelled' | 'refused' | 'limit_exceeded' | 'unknown' | string
  protocol_version?: number
  message_id?: string
  text?: string
  messageId?: string
  message?: string
  options?: unknown[]
  acp_session_id?: string
  sessionId?: string
  title?: string
  description?: string
  used?: number
  size?: number
  state?: { state?: string; stopReason?: string } | null
  capabilities?: { cancel?: Record<string, unknown> | null } | null
  cwd?: string | null
  toolCallId?: string
  toolCall?: Record<string, unknown>
  status?: string
  entries?: { content?: string; status?: string }[]
  content?: string | SessionContentPart | SessionContentPart[]
  attachments?: PromptAttachment[]
  permission_id?: string
  tool_call?: unknown
  elicitation_id?: string
  request_id?: string
  option_id?: string | null
  cancel?: boolean
  mode?: { requestedSchema?: { properties?: Record<string, { type?: string; title?: string; description?: string; enum?: unknown[]; default?: unknown }>; required?: string[] }; url?: string; [key: string]: unknown }
  response_data?: Record<string, string | number | boolean | string[]>
  action?: 'accept' | 'decline' | 'cancel'
}
export type SessionEvent = {
  id: number
  source: string
  kind: string
  payload: SessionEventPayload
  created_at?: string
}
export type SessionConfigChoice = { value: string; name: string }
export type SessionConfigGroup = { group: string; name: string; options: SessionConfigChoice[] }
export type SessionConfigOption = {
  id: string
  name: string
  category?: string | null
  type?: string
  currentValue: string
  options: (SessionConfigChoice | SessionConfigGroup)[]
}
export type ACPPermissionOption = {
  optionId: string
  name: string
  kind: 'allow_once' | 'allow_always' | 'reject_once' | 'reject_always'
}
