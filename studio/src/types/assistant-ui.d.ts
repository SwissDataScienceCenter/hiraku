import type { ComponentType, ReactNode } from 'react'

export type MessagePart =
  | { type: 'text'; text: string }
  | {
      type: 'tool-call'
      toolCallId: string
      toolName: string
      args: Record<string, unknown>
      argsText: string
      result?: unknown
      isError?: boolean
      isPreliminary?: boolean
    }

export type ThreadMessageLike = {
  id?: string
  role: 'user' | 'assistant' | 'system'
  content: string | readonly MessagePart[]
  status?: { type: 'running' | 'complete' | 'incomplete' }
  createdAt?: Date
}

export type AppendMessage = {
  content: readonly { type: string; text?: string }[]
}

type PrimitiveProps = { className?: string; children?: ReactNode }
type ToolCallMessagePartProps = Extract<MessagePart, { type: 'tool-call' }> & {
  status: { type: 'running' | 'complete' | 'incomplete' | 'requires-action' }
}

export const ActionBarPrimitive: {
  Root: ComponentType<PrimitiveProps & { autohide?: 'always' | 'not-last' | 'never'; hideWhenRunning?: boolean }>
  ExportMarkdown: ComponentType<PrimitiveProps & { filename?: string; onExport?: (content: string) => void | Promise<void>; 'aria-label'?: string; title?: string }>
}
export const ErrorPrimitive: {
  Root: ComponentType<PrimitiveProps & { role?: string }>
  Message: ComponentType<PrimitiveProps>
}
export const AuiIf: ComponentType<{
  condition: (state: { thread: { isEmpty: boolean } }) => boolean
  children?: ReactNode
}>
export const AssistantRuntimeProvider: ComponentType<{
  runtime: unknown
  children?: ReactNode
}>
export const ComposerPrimitive: {
  Root: ComponentType<PrimitiveProps>
  Input: ComponentType<PrimitiveProps & { placeholder?: string; rows?: number }>
  Send: ComponentType<PrimitiveProps>
  Cancel: ComponentType<PrimitiveProps>
}
export const MessagePrimitive: {
  Root: ComponentType<PrimitiveProps>
  Parts: ComponentType<{
    components?: {
      Text?: ComponentType<{ text: string }>
      tools?: { Fallback?: ComponentType<ToolCallMessagePartProps> }
    }
    children?: (value: { part: MessagePart }) => ReactNode
  }>
}
export const ThreadPrimitive: {
  Root: ComponentType<PrimitiveProps>
  Viewport: ComponentType<PrimitiveProps & { turnAnchor?: 'top' | 'bottom' }>
  ViewportFooter: ComponentType<PrimitiveProps>
  Suggestion: ComponentType<PrimitiveProps & { prompt: string; send?: boolean }>
  ScrollToBottom: ComponentType<PrimitiveProps & { 'aria-label'?: string; title?: string }>
  Messages: ComponentType<{
    children: (props: { message: { role: string; content: readonly MessagePart[] } }) => ReactNode
  }>
}
export const ThreadListPrimitive: {
  Root: ComponentType<PrimitiveProps>
  Items: ComponentType<{ children: (value: { threadListItem: { id: string } }) => ReactNode }>
}
export const ThreadListItemPrimitive: {
  Root: ComponentType<PrimitiveProps>
  Trigger: ComponentType<PrimitiveProps & { disabled?: boolean }>
  Title: ComponentType<PrimitiveProps & { fallback?: ReactNode }>
}
export function useExternalStoreRuntime(options: {
  messages: readonly ThreadMessageLike[]
  isRunning: boolean
  convertMessage: (message: ThreadMessageLike) => ThreadMessageLike
  onNew: (message: AppendMessage) => Promise<void>
  onCancel: () => Promise<void>
  adapters?: {
    threadList?: {
      threadId?: string
      threads?: readonly { id: string; remoteId?: string; status: 'regular'; title?: string; custom?: Record<string, unknown> }[]
      onSwitchToThread?: (threadId: string) => Promise<void> | void
      onSwitchToNewThread?: () => Promise<void> | void
      onDelete?: (threadId: string) => Promise<void> | void
    }
  }
}): unknown
