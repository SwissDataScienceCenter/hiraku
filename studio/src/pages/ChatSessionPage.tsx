import type { ReactNode } from 'react'
import { ArrowLeft, CircleStop, ChevronRight, X } from 'lucide-react'
import { useState } from 'react'
import PageHeading from '@/components/PageHeading'
import SessionStatus from '@/components/SessionStatus'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import type { Session } from '@/types/studio'
import './ChatSessionPage.css'

export default function ChatSessionPage({ title, description, status, runner, worktree, primarySession, delegatedAgents = [], selectedAgent, selectedAgentRunner, selectedAgentWorktree, selectedAgentContent, onCloseAgent, onBack, onOpenAgent, onStopAgent, children }: {
  title: string
  description: string
  status: string
  runner: string
  worktree?: string | null
  primarySession: Session
  delegatedAgents?: Session[]
  selectedAgent?: Session
  selectedAgentRunner?: string
  selectedAgentWorktree?: string | null
  selectedAgentContent?: ReactNode
  onCloseAgent?: () => void
  onBack: () => void
  onOpenAgent?: (session: Session) => void
  onStopAgent?: (session: Session) => Promise<void>
  children: ReactNode
}) {
  const [actionError, setActionError] = useState('')
  async function stopAgent(session: Session) {
    setActionError('')
    try { await onStopAgent?.(session) }
    catch (error) { setActionError(error instanceof Error ? error.message : 'Could not stop agent') }
  }
  const runningAgents = delegatedAgents.filter((agent) => ['queued', 'starting', 'active'].includes(agent.status)).length
  const stoppingAgents = delegatedAgents.filter((agent) => agent.status === 'cancel_requested').length

  return <section className="chat-session-page">
    <PageHeading eyebrow="PRIVATE RESEARCH CHAT" title={title} description={description} action={<Button variant="outline" onClick={onBack}><ArrowLeft size={15} /> Chats</Button>} />
    <div className="chat-session-meta"><SessionStatus status={status} /><span>{runner}</span>{worktree && <span title={worktree}>{worktree}</span>}{['queued', 'starting', 'active'].includes(status) && <Button variant="outline" size="sm" onClick={() => void stopAgent(primarySession)}><CircleStop size={14} /> Stop agent</Button>}</div>
    {actionError && <p className="form-error chat-action-error" role="alert">{actionError}</p>}
    {delegatedAgents.length > 0 && <section className="delegated-agents" aria-label="Delegated agent sessions"><header><div><p className="eyebrow">Delegated sessions</p><span>{runningAgents} running · {stoppingAgents} stopping · {delegatedAgents.length} total</span></div></header><div className="delegated-agent-list">{delegatedAgents.map((agent) => {
      const running = ['queued', 'starting', 'active'].includes(agent.status)
      const task = agent.task?.replace(/\s+/g, ' ').trim() || 'Delegated research task'
      const objective = task.length > 100 ? `${task.slice(0, 97).trimEnd()}…` : task
      return <article className="delegated-agent-row" key={agent.id}>
        <button className="delegated-agent-open" onClick={() => onOpenAgent?.(agent)} aria-label={`Open ${objective}`}>
          <Avatar className="agent-avatar"><AvatarFallback>{agent.agent === 'claude' ? 'C' : '⌘'}</AvatarFallback></Avatar>
          <span className="delegated-agent-copy"><strong>{objective}</strong><span>{agent.agent === 'claude' ? 'Claude Code' : 'Codex'} · Research agent</span><SessionStatus status={agent.status} /></span>
          <ChevronRight size={15} aria-hidden="true" />
        </button>
        {running && <Button className="delegated-agent-stop" variant="ghost" size="icon" aria-label={`Stop ${objective}`} title="Stop subagent" onClick={() => void stopAgent(agent)}><CircleStop size={15} /></Button>}
      </article>
    })}</div></section>}
    <div className={`chat-workspace${selectedAgent ? ' has-agent-panel' : ''}`}>
      <div className="chat-primary-thread">{children}</div>
      {selectedAgent && <aside className="agent-side-panel" aria-label="Agent session details"><header><span>Agent session</span><Button variant="ghost" size="icon" aria-label="Close agent session" onClick={onCloseAgent}><X size={16} /></Button></header><h2>{selectedAgent.task?.split('\n', 1)[0] || 'Delegated agent'}</h2><div className="agent-side-meta"><span>{selectedAgent.agent === 'claude' ? 'Claude Code' : 'Codex'} · Research agent</span><SessionStatus status={selectedAgent.status} /><span>{selectedAgentRunner ?? 'Runner unavailable'}</span>{selectedAgentWorktree && <span title={selectedAgentWorktree}>{selectedAgentWorktree}</span>}</div><details className="agent-task-details"><summary>Full task instructions</summary><p>{selectedAgent.task}</p></details>{selectedAgentContent}</aside>}
    </div>
  </section>
}
