import { lazy, Suspense, useCallback, useMemo, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useOutletContext, useParams, useSearchParams } from 'react-router'
import { CircleStop, LoaderCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { chatPath, chatsPath, projectPath, recordPath, sectionPath, type Section } from '@/lib/routes'
import { projectKeys } from '@/features/projects/queries'
import type { ProjectRouteContext } from '@/app/ProjectRouteContext'
import type { Session } from '@/types/studio'

const ProjectDirectory = lazy(() => import('@/features/projects/ProjectDirectory'))
const Overview = lazy(() => import('@/features/overview/Overview'))
const RecordsPage = lazy(() => import('@/features/records/RecordsPage'))
const JobsPage = lazy(() => import('@/features/jobs/JobsPage'))
const SettingsPage = lazy(() => import('@/features/settings/SettingsPage'))
const LeaderboardsPage = lazy(() => import('@/features/leaderboards/LeaderboardsPage'))
const ComputePage = lazy(() => import('@/features/compute/ComputePage'))
const ChatsPage = lazy(() => import('@/pages/ChatsPage'))
const RecordDetailPage = lazy(() => import('@/pages/RecordDetailPage'))
const ChatCreatePage = lazy(() => import('@/pages/ChatCreatePage'))
const ChatSessionPage = lazy(() => import('@/pages/ChatSessionPage'))
const WorkflowsPage = lazy(() => import('@/pages/WorkflowsPage'))
const ChatActions = lazy(() => import('@/app/layout/ChatActions'))
const SessionChat = lazy(() => import('@/features/chat/SessionChat').then((module) => ({ default: module.SessionChat })))

function Page({ children }: { children: ReactNode }) {
  return <Suspense fallback={<div className="project-data-state"><LoaderCircle className="spin" size={18} /><span>Loading view…</span></div>}>{children}</Suspense>
}

export function ProjectDirectoryRoute() {
  const { projects, openProjectDialog } = useOutletContext<ProjectRouteContext>()
  const navigate = useNavigate()
  return <Page><ProjectDirectory projects={projects} onOpen={(id) => navigate(projectPath(id))} onCreate={openProjectDialog} /></Page>
}

export function OverviewRoute() {
  const context = useOutletContext<ProjectRouteContext>()
  const navigate = useNavigate()
  if (!context.project) return <MissingProject />
  const selectSection = (section: Section) => navigate(sectionPath(context.projectId, section))
  return <Page><Overview project={context.project} records={context.records} jobs={context.jobs} chats={context.chats} runners={context.runtime ? [context.runtime] : []} setSection={selectSection} onRecord={(record) => navigate(recordPath(context.projectId, record.id))} onRefresh={() => void context.refreshProject()} /></Page>
}

export function RecordsRoute() {
  const context = useOutletContext<ProjectRouteContext>()
  const navigate = useNavigate()
  const { '*': recordId } = useParams()
  const [search, setSearch] = useState('')
  const visibleRecords = useMemo(() => context.records.filter((item) => `${item.title ?? ''} ${item.id} ${item.type} ${item.tags?.join(' ') ?? ''}`.toLowerCase().includes(search.toLowerCase())), [context.records, search])
  if (!context.project) return <MissingProject />
  if (recordId !== undefined) return <Page><RecordDetailPage record={context.records.find((record) => record.id === recordId)} records={context.records} onBack={() => navigate(sectionPath(context.projectId, 'Records'))} onRecord={(record) => navigate(recordPath(context.projectId, record.id))} /></Page>
  return <Page><RecordsPage records={visibleRecords} search={search} setSearch={setSearch} onRecord={(record) => navigate(recordPath(context.projectId, record.id))} /></Page>
}

export function SettingsRoute() {
  const { project, runtime } = useOutletContext<ProjectRouteContext>()
  if (!project) return <MissingProject />
  return <Page><SettingsPage projectId={project.id} runners={runtime ? [runtime] : []} /></Page>
}

export function JobsRoute() {
  const { project, jobs, records } = useOutletContext<ProjectRouteContext>()
  const client = useQueryClient()
  if (!project) return <MissingProject />
  return <Page><JobsPage jobs={jobs} records={records} refresh={() => { void client.invalidateQueries({ queryKey: projectKeys.jobs(project.id) }) }} /></Page>
}

export function LeaderboardsRoute() {
  const { projectId, project } = useOutletContext<ProjectRouteContext>()
  return project ? <Page><LeaderboardsPage key={projectId} projectId={projectId} /></Page> : <MissingProject />
}

export function ComputeRoute() {
  const { project, runtime } = useOutletContext<ProjectRouteContext>()
  return project ? <Page><ComputePage runners={runtime ? [runtime] : []} /></Page> : <MissingProject />
}

export function WorkflowsRoute() {
  const { project, chats } = useOutletContext<ProjectRouteContext>()
  const { workflowId } = useParams()
  const navigate = useNavigate()
  if (!project) return <MissingProject />
  const openSession = (sessionId: string) => {
    const match = chats.flatMap((chat) => chat.sessions.map((session) => ({ chat, session }))).find(({ session }) => session.id === sessionId)
    navigate(match ? chatPath(project.id, match.chat.id, match.session.id) : `${chatsPath(project.id)}/${encodeURIComponent(sessionId)}?session=${encodeURIComponent(sessionId)}`)
  }
  return <Page><WorkflowsPage projectId={project.id} workflowId={workflowId} onOpenSession={openSession} /></Page>
}

export function ChatsIndexRoute() { return <ChatsIndex context={useOutletContext<ProjectRouteContext>()} /> }
export function ChatCreateRoute() { return <NewChat context={useOutletContext<ProjectRouteContext>()} /> }
export function ChatDetailRoute() {
  const context = useOutletContext<ProjectRouteContext>()
  const { chatId } = useParams()
  const [searchParams] = useSearchParams()
  if (!context.project) return <MissingProject />
  if (!chatId) return <MissingRoute />
  return <ChatDetail context={context} chatId={chatId} sessionId={searchParams.get('session') ?? undefined} />
}

function ChatsIndex({ context }: { context: ProjectRouteContext }) {
  const navigate = useNavigate()
  const project = context.project!
  return <Page><ChatsPage chats={context.chats} onCreate={() => navigate(`${chatsPath(project.id)}/new`)} onOpen={(chat, session) => navigate(chatPath(project.id, chat.id, session.id))}
    stopAction={(chat, session) => <Button variant="ghost" size="icon" aria-label={`Stop ${chat.title}`} onClick={() => { void api(`/api/v1/projects/${project.id}/sessions/${session.id}/cancel`, { method: 'POST' }).then(context.refreshProject).catch((issue: unknown) => context.setError(issue instanceof Error ? issue.message : 'Could not stop agent session')) }}><CircleStop size={15} /></Button>}
    deleteAction={(chat) => <ChatActions projectId={project.id} chat={chat} onDeleted={() => void context.refreshProject()} />} /></Page>
}

function NewChat({ context }: { context: ProjectRouteContext }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const project = context.project!
  const runners = context.runtime ? [context.runtime] : []
  const prepare = useCallback((input: { agent: string }) => api<Session>(`/api/v1/projects/${project.id}/sessions`, { method: 'POST', body: JSON.stringify(input) }), [project.id])
  const discard = useCallback(async (id: string) => { try { await api(`/api/v1/projects/${project.id}/sessions/${id}`, { method: 'DELETE' }) } catch { /* Draft may already be removed. */ } }, [project.id])
  const create = async (input: { session_id: string; objective: string; config_options: { config_id: string; value: string }[]; attachments: import('@/types/studio').ChatPromptAttachment[] }) => {
    for (const option of input.config_options) await api(`/api/v1/projects/${project.id}/sessions/${input.session_id}/config-option`, { method: 'POST', body: JSON.stringify(option) })
    await api(`/api/v1/projects/${project.id}/sessions/${input.session_id}/prompt`, { method: 'POST', body: JSON.stringify({ text: input.objective, client_id: crypto.randomUUID(), attachments: input.attachments }) })
    await client.invalidateQueries({ queryKey: projectKeys.sessions(project.id) })
    navigate(chatPath(project.id, input.session_id, input.session_id))
  }
  return <Page><ChatCreatePage projectId={project.id} runners={runners} onBack={() => navigate(projectPath(project.id))} onPrepare={prepare} onDiscard={discard} onCreate={create} /></Page>
}

function ChatDetail({ context, chatId, sessionId }: { context: ProjectRouteContext; chatId: string; sessionId?: string }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const project = context.project!
  const chat = context.chats.find((item) => item.id === chatId)
  const primary = chat?.sessions.find((session) => !session.parent_session_id)
  const selected = chat?.sessions.find((session) => session.id === sessionId) ?? primary
  if (!chat || !primary) return <div className="entity-missing"><h1>Chat not found</h1><p>This chat is unavailable in the current project.</p></div>
  const refresh = async () => { await client.invalidateQueries({ queryKey: projectKeys.sessions(project.id) }) }
  const retry = async () => {
    const result = await api<{ session_id: string }>(`/api/v1/projects/${project.id}/sessions/${chat.id}/retry`, { method: 'POST' })
    await refresh()
    navigate(chatPath(project.id, chat.id, result.session_id))
  }
  const rename = async (title: string) => {
    const updated = await api<Session>(`/api/v1/projects/${project.id}/sessions/${primary.id}`, { method: 'PATCH', body: JSON.stringify({ title }) })
    client.setQueryData<Session[]>(projectKeys.sessions(project.id), (sessions = []) => sessions.map((session) => session.id === primary.id ? { ...session, title: updated.title } : session))
  }
  const cancel = async (session: Session) => { await api(`/api/v1/projects/${project.id}/sessions/${session.id}/cancel`, { method: 'POST' }); await refresh() }
  return <Page><ChatSessionPage primarySession={primary} title={chat.title} description={chat.objective} status={primary.status} runner="This computer" worktree={primary.worktree_path} delegatedAgents={chat.sessions.filter((session) => session.parent_session_id)} selectedAgent={selected?.parent_session_id ? selected : undefined} selectedAgentRunner="This computer" selectedAgentWorktree={selected?.worktree_path} selectedAgentContent={selected?.parent_session_id && selected ? <SessionChat key={selected.id} projectId={project.id} session={selected} chatId={chat.id} /> : undefined} onCloseAgent={() => navigate(chatPath(project.id, chat.id, primary.id))} onOpenAgent={(session) => navigate(chatPath(project.id, chat.id, session.id))} onStopAgent={cancel} onRetry={retry} onRename={rename}><SessionChat key={primary.id} projectId={project.id} session={primary} chatId={chat.id} onRetry={retry} /></ChatSessionPage></Page>
}

export function MissingRoute() { return <div className="entity-missing"><h1>Page not found</h1><p>This page is not available in this Studio.</p></div> }
function MissingProject() { return <div className="entity-missing"><h1>Project not found</h1><p>This project is not available in this Studio.</p></div> }
