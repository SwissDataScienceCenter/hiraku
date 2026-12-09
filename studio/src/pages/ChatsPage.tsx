import { useMemo, useState, type ReactNode } from 'react'
import { ChevronRight, Search, ShieldCheck, Sparkles } from 'lucide-react'
import PageHeading from '@/components/PageHeading'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import SessionStatus from '@/components/SessionStatus'
import { agentName } from '@/lib/agent-name'
import {
  AssistantRuntimeProvider, ThreadListItemPrimitive, ThreadListPrimitive,
  useExternalStoreRuntime, type ThreadMessageLike,
} from '@assistant-ui/react'
import type { ResearchChat, Session } from '@/types/studio'

export default function ChatsPage({ chats, onCreate, onOpen, stopAction, deleteAction }: {
  chats: ResearchChat[]
  onCreate: () => void
  onOpen: (chat: ResearchChat, session: Session) => void
  stopAction: (chat: ResearchChat, session: Session) => ReactNode
  deleteAction: (chat: ResearchChat, disabled: boolean) => ReactNode
}) {
  const [search, setSearch] = useState('')
  const shown = useMemo(() => chats.filter((chat) =>
    `${chat.title} ${chat.objective} ${chat.sessions.map((session) => `${session.agent} ${session.task ?? ''}`).join(' ')}`
      .toLowerCase().includes(search.trim().toLowerCase())), [chats, search])
  const chatsById = useMemo(() => new Map(shown.map((chat) => [chat.id, chat])), [shown])
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: [],
    isRunning: false,
    convertMessage: (message) => message,
    onNew: async () => undefined,
    onCancel: async () => undefined,
    adapters: { threadList: {
      threads: shown.map((chat) => ({
        id: chat.id,
        remoteId: chat.id,
        status: 'regular' as const,
        title: chat.title,
      })),
      onSwitchToThread: (id) => {
        const chat = chatsById.get(id)
        const primary = chat?.sessions.find((session) => session.id === chat.primary_session_id)
        if (chat && primary) onOpen(chat, primary)
      },
      onSwitchToNewThread: onCreate,
    } },
  })

  return <>
    <PageHeading eyebrow="RESEARCH CHAT" title="Chats" description="Agent conversations stored in this local Studio workspace." action={<Button onClick={onCreate}><Sparkles size={15} /> New chat</Button>} />
    <div className="chat-privacy-note"><ShieldCheck size={15} /><span>Chats and session history stay in your local Studio database.</span></div>
    <section className="chat-browser" aria-label="Private research chats">
      <div className="chat-browser-tools"><div className="search-field"><Search size={15} /><Input aria-label="Search chats" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search chats…" /></div><span>{shown.length} {shown.length === 1 ? 'chat' : 'chats'}</span></div>
      {shown.length ? <AssistantRuntimeProvider runtime={runtime}><ThreadListPrimitive.Root className="chat-list"><ThreadListPrimitive.Items>{({ threadListItem }) => {
        const chat = chatsById.get(threadListItem.id)
        if (!chat) return null
        const primary = chat.sessions.find((session) => session.id === chat.primary_session_id)
        const agentCount = chat.sessions.length + (chat.native_subagent_count ?? 0)
        const active = chat.sessions.some((session) => ['queued', 'starting', 'active', 'cancel_requested'].includes(session.status))
        const canDelete = !active
        return <ThreadListItemPrimitive.Root className="chat-list-item" key={chat.id}>
          <div className="chat-list-main">
            <ThreadListItemPrimitive.Trigger className="chat-open-row" disabled={!primary}>
              <Avatar className="agent-avatar"><AvatarFallback>{primary ? agentName(primary.agent).slice(0, 1) : '⌘'}</AvatarFallback></Avatar>
              <span className="chat-open-copy"><strong><ThreadListItemPrimitive.Title fallback="Untitled chat" /></strong><span className="chat-objective">{chat.objective}</span><span className="chat-row-meta"><SessionStatus status={primary?.status ?? 'no session'} />{primary && <span>{agentName(primary.agent)}</span>}<span>{agentCount} {agentCount === 1 ? 'agent session' : 'agent sessions'}</span><time dateTime={chat.updated_at}>Updated {new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(chat.updated_at))}</time></span></span>
              <ChevronRight size={16} aria-hidden="true" />
            </ThreadListItemPrimitive.Trigger>
            <div className="chat-row-actions">{primary && ['queued', 'starting', 'active'].includes(primary.status) && stopAction(chat, primary)}{deleteAction(chat, !canDelete)}</div>
          </div>
        </ThreadListItemPrimitive.Root>
      }}</ThreadListPrimitive.Items></ThreadListPrimitive.Root></AssistantRuntimeProvider> : <div className="chat-empty"><Sparkles size={19} /><strong>{chats.length ? 'No matching chats' : 'No private chats yet'}</strong><span>{chats.length ? 'Try a different search.' : 'Start a private agent conversation for a research task.'}</span>{!chats.length && <Button onClick={onCreate}><Sparkles size={15} /> New chat</Button>}</div>}
    </section>
  </>
}
