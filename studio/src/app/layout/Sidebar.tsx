import { useMemo, useState } from 'react'
import {
  AssistantRuntimeProvider, ThreadListItemPrimitive, ThreadListPrimitive, useExternalStoreRuntime,
  type ThreadMessageLike,
} from '@assistant-ui/react'
import { PanelLeftClose, PanelLeftOpen, Plus, Search, Settings, X } from 'lucide-react'
import { Tooltip as AppTooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { agentName } from '@/lib/agent-name'
import { timeAgo } from '@/lib/time'
import type { Section } from '@/lib/routes'
import type { ResearchChat, Session } from '@/types/studio'
import ChatActions from './ChatActions'
import { navGroups } from './navigation'

function sessionIndicator(session: Session) {
  if (session.waiting_for_input) return { tone: 'waiting', label: 'Waiting for input' }
  if (['queued', 'starting', 'active', 'running', 'cancel_requested'].includes(session.status)) return { tone: 'running', label: session.status.replaceAll('_', ' ') }
  if (['failed', 'error', 'interrupted'].includes(session.status)) return { tone: 'failed', label: session.status }
  return { tone: 'idle', label: session.status === 'completed' ? 'Idle' : session.status.replaceAll('_', ' ') }
}

function RecentChats({ projectId, chats, activeChatId, activeSessionId, onCreate, onOpen, onDelete }: {
  projectId: string
  chats: ResearchChat[]
  activeChatId: string
  activeSessionId?: string
  onCreate: () => void
  onOpen: (chat: ResearchChat, session: Session) => void
  onDelete: (chat: ResearchChat) => void
}) {
  const [query, setQuery] = useState('')
  const shown = useMemo(() => chats.filter((chat) =>
    `${chat.title} ${chat.objective} ${chat.sessions.map((session) => `${session.agent} ${session.objective}`).join(' ')}`
      .toLowerCase().includes(query.trim().toLowerCase())), [chats, query])
  const chatsById = useMemo(() => new Map(shown.map((chat) => [chat.id, chat])), [shown])
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: [], isRunning: false, convertMessage: (message) => message,
    onNew: async () => undefined, onCancel: async () => undefined,
    adapters: { threadList: {
      threads: shown.map((chat) => ({ id: chat.id, remoteId: chat.id, status: 'regular' as const, title: chat.title })),
      onSwitchToThread: (id) => {
        const chat = chatsById.get(id)
        const primary = chat?.sessions.find((session) => !session.parent_session_id)
        if (chat && primary) onOpen(chat, primary)
      },
      onSwitchToNewThread: onCreate,
    } },
  })

  return <AssistantRuntimeProvider runtime={runtime}><TooltipProvider delayDuration={350}>
    <ThreadListPrimitive.Root className="session-nav-list" aria-label="Recent agent sessions">
      <ThreadListPrimitive.New className="session-nav-create"><Plus size={14} />New session</ThreadListPrimitive.New>
      {chats.length > 0 && <label className="session-nav-search"><Search size={13} /><Input aria-label="Search sessions" placeholder="Search sessions" value={query} onChange={(event) => setQuery(event.target.value)} /></label>}
      {shown.length ? <ThreadListPrimitive.Items>{({ threadListItem }) => {
        const chat = chatsById.get(threadListItem.id)
        if (!chat) return null
        const primary = chat.sessions.find((session) => !session.parent_session_id)
        const children = chat.sessions.filter((session) => session.parent_session_id)
        if (!primary) return null
        const state = sessionIndicator(primary)
        return <div className="session-nav-group" key={chat.id}>
          <ThreadListItemPrimitive.Root className={cn('session-nav-item', 'thread-list-item', chat.id === activeChatId && !activeSessionId && 'active')} aria-current={chat.id === activeChatId && !activeSessionId ? 'page' : undefined}>
            <AppTooltip>
              <TooltipTrigger asChild><ThreadListItemPrimitive.Trigger className="session-nav-trigger" title={chat.title}>
                <span className={`session-nav-status ${state.tone}`} title={state.label} aria-label={state.label} />
                <ThreadListItemPrimitive.Title fallback="Untitled session" />
              </ThreadListItemPrimitive.Trigger></TooltipTrigger>
              <TooltipContent side="right" align="start" sideOffset={8} className="chat-hover-preview">
                <strong className="chat-hover-title">{chat.title}</strong>
                {chat.objective && <p className="chat-hover-objective">{chat.objective}</p>}
                <div className="chat-hover-divider" />
                <div className="chat-hover-section-heading">Sessions <span>{chat.sessions.length}</span></div>
                <div className="chat-hover-sessions">{chat.sessions.slice(0, 3).map((item) => {
                  const itemState = sessionIndicator(item)
                  return <div className="chat-hover-session" key={item.id}>
                    <span className={`session-nav-status ${itemState.tone}`} />
                    <span className="chat-hover-agent">{agentName(item.agent)}</span>
                    <span className="chat-hover-status">{itemState.label}</span>
                    <time>{timeAgo(item.updated_at)}</time>
                  </div>
                })}</div>
                {chat.sessions.length > 3 && <small className="chat-hover-more">and {chat.sessions.length - 3} more</small>}
              </TooltipContent>
            </AppTooltip>
            <ChatActions projectId={projectId} chat={chat} onDeleted={() => onDelete(chat)} />
          </ThreadListItemPrimitive.Root>
          {children.map((session) => {
            const childState = sessionIndicator(session)
            const name = session.objective?.split('\n', 1)[0]?.trim() || 'Delegated agent'
            return <button key={session.id} className={cn('session-nav-item child', activeChatId === chat.id && activeSessionId === session.id && 'active')} title={name} onClick={() => onOpen(chat, session)}>
              <span className={`session-nav-status ${childState.tone}`} title={childState.label} aria-label={childState.label} /><span>{name}</span>
            </button>
          })}
        </div>
      }}</ThreadListPrimitive.Items> : <p className="session-nav-empty">{chats.length ? 'No matching sessions' : 'No sessions yet'}</p>}
    </ThreadListPrimitive.Root>
  </TooltipProvider></AssistantRuntimeProvider>
}

export default function Sidebar({ projectId, section, isSettings, chats, activeChatId, activeSessionId, activeJobs, mobileOpen, collapsed, onMobileOpenChange, onCollapsedChange, onNavigate, onOpenChat, onCreateChat, onOpenSettings, onDeleteChat }: {
  projectId: string
  section: string
  isSettings: boolean
  chats: ResearchChat[]
  activeChatId: string
  activeSessionId?: string
  activeJobs: number
  mobileOpen: boolean
  collapsed: boolean
  onMobileOpenChange: (open: boolean) => void
  onCollapsedChange: (collapsed: boolean) => void
  onNavigate: (section: Section) => void
  onOpenChat: (chat: ResearchChat, session: Session) => void
  onCreateChat: () => void
  onOpenSettings: () => void
  onDeleteChat: (chat: ResearchChat) => void
}) {
  return <>
    <aside id="project-sidebar" className={cn('sidebar', mobileOpen && 'sidebar-open', collapsed && 'sidebar-collapsed')}>
      <div className="project-nav">
        <div className="project-nav-head"><strong>Workspace</strong><button className="icon-button sidebar-toggle" onClick={() => onCollapsedChange(!collapsed)} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!collapsed} aria-controls="project-sidebar">{collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}</button><button className="icon-button close-nav" onClick={() => onMobileOpenChange(false)} aria-label="Close navigation"><X size={17} /></button></div>
        {navGroups.map(({ label: group, items }) => <nav className="main-nav" aria-label={`${group} navigation`} key={group}>
          <span className="sidebar-section-label">{group}</span>
          {items.map(({ section: destination, label, icon: Icon, disabled }) => <button key={destination} aria-label={label} title={disabled ? `${label} (coming soon)` : label} disabled={disabled || !projectId} aria-current={section === destination ? 'page' : undefined} className={cn('nav-link', section === destination && 'nav-active')} onClick={() => onNavigate(destination)}><Icon size={16} /><span>{label}</span>{destination === 'Jobs' && activeJobs > 0 && <span className="nav-count">{activeJobs}</span>}</button>)}
          {group === 'Recent sessions' && <RecentChats projectId={projectId} chats={chats} activeChatId={activeChatId} activeSessionId={activeSessionId} onCreate={onCreateChat} onOpen={onOpenChat} onDelete={onDeleteChat} />}
        </nav>)}
        <div className="sidebar-spacer" />
        <button className="nav-link" aria-label="Settings" title="Settings" aria-current={isSettings ? 'page' : undefined} disabled={!projectId} onClick={onOpenSettings}><Settings size={16} /><span>Settings</span></button>
      </div>
    </aside>
    {mobileOpen && <button aria-label="Close menu" className="mobile-scrim" onClick={() => onMobileOpenChange(false)} />}
  </>
}
