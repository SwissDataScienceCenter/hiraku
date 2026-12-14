import { useCallback, useEffect, useMemo, useState } from 'react'
import { Outlet, useMatches, useNavigate, useParams, useSearchParams } from 'react-router'
import { Activity } from 'lucide-react'
import type { ThemeChoice } from '@/lib/theme'
import { useTheme } from '@/lib/theme'
import { useProjectsQuery, useProjectQueries } from '@/features/projects/queries'
import type { Project, Section } from '@/features/projects/types'
import { projectPath } from '@/lib/routes'
import type { ResearchChat, Session } from '@/types/studio'
import { chatPath, chatsPath, sectionPath } from '@/lib/routes'
import type { ProjectRouteContext } from '@/app/ProjectRouteContext'
import ApplicationDialogs from './ApplicationDialogs'
import CommandPalette from './CommandPalette'
import Sidebar from './Sidebar'
import Topbar from './Topbar'
import { useProjectEventInvalidation } from '@/features/projects/events'

const EMPTY_PROJECTS: Project[] = []

function routeSection(value: unknown): Section {
  const sections: Record<string, Section> = {
    overview: 'Overview', records: 'Records', chats: 'Chats', jobs: 'Jobs',
    workflows: 'Workflows', leaderboards: 'Leaderboards', compute: 'Compute',
  }
  return typeof value === 'string' ? sections[value] ?? 'Overview' : 'Overview'
}

export default function ProjectLayout() {
  const navigate = useNavigate()
  const params = useParams()
  const [searchParams] = useSearchParams()
  const matches = useMatches()
  const routeMeta = matches.reduce<Record<string, unknown>>((result, match) =>
    match.handle && typeof match.handle === 'object' ? { ...result, ...match.handle } : result, {})
  const projectId = params.projectId ?? ''
  useProjectEventInvalidation(projectId)
  const [theme, setTheme] = useTheme()
  const projectsQuery = useProjectsQuery()
  const projects = projectsQuery.data ?? EMPTY_PROJECTS
  const project = projects.find((item) => item.id === projectId)
  const projectQueries = useProjectQueries(projectId, Boolean(project))
  const { records, jobs, runtime, sessions } = projectQueries
  const chats = useMemo(() => sessions.filter((session) => !session.parent_session_id && session.objective.trim()).map((session) => ({
    id: session.id, title: session.title, objective: session.objective,
    created_at: session.created_at, updated_at: session.updated_at,
    sessions: [session, ...sessions.filter((child) => child.parent_session_id === session.id)],
  })), [sessions])
  const [error, setError] = useState('')
  const [mobileOpen, setMobileOpen] = useState(false)
  const [collapsed, setCollapsed] = useState(false)
  const [commandOpen, setCommandOpen] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const [projectOpen, setProjectOpen] = useState(false)

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setCommandOpen(true)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const refreshQueries = projectQueries.refresh
  const refreshProject = useCallback(async () => {
    if (!project) return
    await refreshQueries()
  }, [project, refreshQueries])

  const context = useMemo<ProjectRouteContext>(() => ({
    projects, project, projectId, records, jobs, runtime, sessions, chats,
    refreshProject, setError, openProjectDialog: () => setProjectOpen(true),
  }), [projects, project, projectId, records, jobs, runtime, sessions, chats, refreshProject, setError, setProjectOpen])
  const routeLeaf = routeMeta.page
  const isSettings = routeLeaf === 'settings'
  const section = routeSection(routeMeta.section === 'settings' ? 'overview' : routeMeta.section)
  const recordId = routeLeaf === 'record' ? params['*'] ?? '' : ''
  const recordTitle = records.find((record) => record.id === recordId)?.title
  const chatId = routeLeaf === 'chat' ? params.chatId ?? '' : ''
  const chat = chats.find((item) => item.id === chatId)
  const breadcrumb = isSettings ? 'Settings'
    : routeLeaf === 'chat-create' ? 'New session'
      : recordId ? recordTitle ?? recordId
        : chat?.title ?? section
  const selectedSessionId = searchParams.get('session') ?? undefined
  const selectedChat = chat?.sessions.find((session) => session.id === selectedSessionId)
    ?? chat?.sessions.find((session) => !session.parent_session_id)
  const activeJobs = jobs.filter((job) => ['queued', 'dispatched', 'active', 'running'].includes(job.state.toLowerCase())).length
  const backendStatus = projectQueries.hasError ? 'Failed to connect'
    : projectQueries.isLoading ? 'Connecting' : 'Connected'

  function navigateToSection(destination: Section) {
    if (projectId) navigate(sectionPath(projectId, destination))
  }

  function selectProject(id: string) {
    const destination = projectId ? section : 'Overview'
    navigate(sectionPath(id, destination))
  }

  function openChat(target: ResearchChat, session: Session) {
    navigate(chatPath(projectId, target.id, session.id))
  }

  async function loadProjects() {
    const result = await projectsQuery.refetch()
    if (result.error) throw result.error
  }

  async function createProject(added: Project & { path: string }) {
    await loadProjects()
    navigate(projectPath(added.id))
  }

  async function retry() {
    setError('')
    try {
      if (projectId) await refreshProject()
      else await loadProjects()
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : 'Could not refresh Studio data')
    }
  }

  const loading = projectsQuery.isLoading
  const projectMissing = Boolean(projectId && !project && !loading)

  return <div className="studio-shell">
    {loading ? <div className="workspace-skeleton" role="status"><span className="sr-only">Opening your workspace…</span><aside aria-hidden="true"><i className="skeleton-brand" /><i className="skeleton-project" /><i className="skeleton-nav" /><i className="skeleton-nav" /><i className="skeleton-nav" /><i className="skeleton-nav" /></aside><main aria-hidden="true"><i className="skeleton-topbar" /><i className="skeleton-heading" /><div className="skeleton-stats"><i /><i /><i /><i /></div><div className="skeleton-panels"><i /><i /></div></main></div> : <>
      <Topbar
        project={project} projects={projects} projectId={projectId} breadcrumb={breadcrumb}
        apiStatus={backendStatus} apiLoading={projectQueries.isLoading} theme={theme as ThemeChoice} setTheme={setTheme}
        onProjectSelect={selectProject} onHome={() => navigate('/')}
        onOpenCommand={() => setCommandOpen(true)} onOpenHelp={() => setHelpOpen(true)}
        onOpenProjectDialog={() => setProjectOpen(true)} onOpenMobileNav={() => setMobileOpen(true)}
        onCreateChat={() => navigate(`${chatsPath(projectId)}/new`)}
      />
      {project && <Sidebar
        projectId={projectId} section={section} isSettings={isSettings} chats={chats}
        activeChatId={chatId} activeSessionId={selectedChat?.id} activeJobs={activeJobs}
        mobileOpen={mobileOpen} collapsed={collapsed}
        onMobileOpenChange={setMobileOpen} onCollapsedChange={setCollapsed}
        onNavigate={(destination) => { setMobileOpen(false); navigateToSection(destination) }}
        onOpenChat={openChat} onCreateChat={() => navigate(`${chatsPath(projectId)}/new`)}
        onOpenSettings={() => navigate(`${projectPath(projectId)}/settings`)}
        onDeleteChat={(target) => {
          void refreshProject()
          if (target.id === chatId) navigate(projectPath(projectId))
        }}
      />}
      <main className="main-area"><div className="page-scroll">
        {error && <div className="inline-error" role="alert"><span>{error}</span><button onClick={() => void retry()}><Activity size={14} /> Retry</button></div>}
        {projectMissing ? <div className="entity-missing"><h1>Project not found</h1><p>This project is not available in this Studio.</p></div> : <Outlet context={context} />}
      </div></main>
      <CommandPalette open={commandOpen} onOpenChange={setCommandOpen} onNavigate={(destination) => { setMobileOpen(false); navigateToSection(destination) }} />
      <ApplicationDialogs
        helpOpen={helpOpen} onHelpOpenChange={setHelpOpen} projectOpen={projectOpen}
        onProjectOpenChange={setProjectOpen} onProjectCreated={createProject}
        onError={setError}
      />
    </>}
  </div>
}
