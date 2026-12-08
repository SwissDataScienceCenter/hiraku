import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { ColumnDef } from '@tanstack/react-table'
import { Command as CommandMenu } from 'cmdk'
import { motion } from 'motion/react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Group, Panel, Separator as ResizeHandle } from 'react-resizable-panels'
import { useLocation, useNavigate } from 'react-router'
import {
  ActionBarPrimitive, AuiIf, AssistantRuntimeProvider, ComposerPrimitive,
  ErrorPrimitive, MessagePrimitive, ThreadPrimitive, useExternalStoreRuntime,
  type AppendMessage, type ThreadMessageLike,
} from '@assistant-ui/react'
import {
  Activity, ArrowDown, ArrowUpDown, ArrowUpRight, Atom, BookOpen, Check, ChevronDown, CircleStop,
  ChevronRight, CircleHelp, Command, Cpu, Moon,
  FlaskConical, FolderKanban, Layers3, LoaderCircle, LogOut,
  Menu, MoreHorizontal, Network, PanelLeftClose, PanelLeftOpen, Plus, Search, Send, Settings2, ShieldCheck, Workflow,
  Download, Sparkles, Sun, TerminalSquare, Trash2, Users, X,
} from 'lucide-react'
import DataTable from '@/components/DataTable'
import PageHeading from '@/components/PageHeading'
import SessionStatus from '@/components/SessionStatus'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader,
  DialogTitle, DialogTrigger,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Separator } from '@/components/ui/separator'
import { cn } from '@/lib/utils'
import { useTheme, type ThemeChoice } from '@/lib/theme'
import MarkdownContent from '@/components/MarkdownContent'
import RecordDetailPage from '@/pages/RecordDetailPage'
import ChatCreatePage from '@/pages/ChatCreatePage'
import ChatSessionPage from '@/pages/ChatSessionPage'
import ChatsPage from '@/pages/ChatsPage'
import type { RecordItem, ResearchChat, Runner, Session } from '@/types/studio'
import './App.css'

type Project = { id: string; name: string; role: string; created_at: string }
type JobResult = { logs?: { stdout?: string | null; stderr?: string | null }; error?: string }
type LeaderboardInfo = { name: string; source_type: 'csv' | 'mlflow' | 'wandb' | 'unknown'; metrics: { name: string; direction?: 'minimize' | 'maximize' }[] | null }
type LeaderboardRun = Record<string, unknown> & { id: string; url?: string | null; record_id?: string | null; metrics?: Record<string, unknown>; params?: Record<string, unknown>; commit?: string | null; timestamp?: string | null }
type Job = {
  id: string; record_id?: string; runner_id: string; executor: string
  command: string[]; state: string; result?: JobResult; updated_at: string
}
type StoredChatMessage = { id: string; role: 'user' | 'assistant'; content: string; session_id?: string | null; created_at: string }
type SessionEvent = {
  id: number; source: string; kind: string; payload: SessionEventPayload
}
type SessionContentPart = { type?: string; text?: string; content?: SessionContentPart[] }
type SessionEventPayload = {
  client_id?: string; message_id?: string; text?: string; messageId?: string; message?: string
  acp_session_id?: string; sessionId?: string; title?: string; description?: string
  state?: { state?: string; stopReason?: string } | null
  capabilities?: { cancel?: Record<string, unknown> | null } | null
  cwd?: string | null; toolCallId?: string; toolCall?: Record<string, unknown>; status?: string
  content?: string | { text?: string } | SessionContentPart[]
  permission_id?: string; tool_call?: unknown
}
type NativeSubagent = {
  id: string; title?: string; description?: string; state?: SessionEventPayload['state']
  capabilities?: SessionEventPayload['capabilities']; cwd?: string | null
}
function isPermissionRequest(event: SessionEvent): event is SessionEvent & { payload: SessionEventPayload & { permission_id: string } } {
  return event.kind === 'permission_request' && typeof event.payload.permission_id === 'string'
}
function nativeSessionIsActive(state?: string | null) {
  return ['queued', 'starting', 'active', 'running', 'working'].includes((state ?? 'working').toLowerCase())
}
function contentText(content: SessionEventPayload['content']): string {
  if (typeof content === 'string') return content
  if (Array.isArray(content)) return content.map((part) => part.text ?? contentText(part.content)).join('')
  return content?.text ?? ''
}
function AgentToolCall(part: { toolName: string; argsText: string; args: unknown; result?: unknown; isError?: boolean; status: { type: string } }) {
  const result = part.result && typeof part.result === 'object' ? part.result as { acpStatus?: string; value?: unknown } : undefined
  const output = result?.value ?? part.result
  return <details className="assistant-tool-call"><summary><span>{part.toolName}</span><Badge variant="secondary">{result?.acpStatus ?? (part.isError ? 'failed' : part.status.type)}</Badge></summary><div><strong>Input</strong><pre>{part.argsText || JSON.stringify(part.args, null, 2)}</pre>{output != null && <><strong>Output</strong><pre>{typeof output === 'string' ? output : JSON.stringify(output, null, 2)}</pre></>}</div></details>
}
type User = { id: string; name: string; email: string }
type Section = 'Overview' | 'Records' | 'Chats' | 'Jobs' | 'Leaderboards' | 'Team' | 'Compute' | 'Settings'

function routeFrom(pathname: string) {
  const match = pathname.match(/^\/p\/([^/]+)\/(records|chats)(?:\/(.*))?$/)
  const section = match?.[2]
  const tail = match?.[3]?.split('/').map(decodeURIComponent).join('/') ?? ''
  return {
    projectId: match ? decodeURIComponent(match[1]) : '',
    section,
    recordId: section === 'records' ? tail : '',
    chatId: section === 'chats' && tail !== 'new' ? tail : '',
    isNewChat: section === 'chats' && tail === 'new',
  }
}

const projectPath = (id: string) => `/p/${encodeURIComponent(id)}`
const recordsPath = (id: string) => `${projectPath(id)}/records`
const chatsPath = (id: string) => `${projectPath(id)}/chats`
const recordPath = (projectId: string, recordId: string) =>
  `${recordsPath(projectId)}/${recordId.split('/').map(encodeURIComponent).join('/')}`
const chatPath = (projectId: string, chatId: string, sessionId: string) =>
  `${chatsPath(projectId)}/${encodeURIComponent(chatId)}?session=${encodeURIComponent(sessionId)}`

class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  })
  if (!response.ok) {
    const problem = await response.json().catch(() => null)
    throw new ApiError(problem?.detail ?? `${response.status} ${response.statusText}`, response.status)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

const navGroups: { label: string; items: { section: Section; label: string; icon: typeof Atom }[] }[] = [
  { label: 'Project', items: [
    { section: 'Overview', label: 'Overview', icon: Layers3 },
    { section: 'Records', label: 'Records', icon: BookOpen },
    { section: 'Jobs', label: 'Jobs', icon: TerminalSquare },
    { section: 'Leaderboards', label: 'Leaderboards', icon: Activity },
  ] },
  { label: 'Workspace', items: [
    { section: 'Chats', label: 'My agent sessions', icon: Sparkles },
  ] },
  { label: 'Administration', items: [
    { section: 'Team', label: 'Team', icon: Users },
    { section: 'Compute', label: 'Compute backends', icon: Cpu },
    { section: 'Settings', label: 'Settings', icon: Settings2 },
  ] },
]
const commandEntries: { label: string; section: Section; icon: typeof Atom }[] = [
  ...navGroups.flatMap((group) => group.items),
]

function initials(name: string) {
  return name.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase()
}

function timeAgo(value: string) {
  const seconds = Math.max(0, Math.floor((Date.now() - new Date(value).getTime()) / 1000))
  if (seconds < 60) return 'just now'
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  return `${Math.floor(seconds / 86400)}d ago`
}

function StatusPill({ state }: { state: string }) {
  const normalized = state.toLowerCase()
  const tone = normalized.includes('complete') || normalized === 'ready' || normalized === 'online'
    ? 'green'
    : normalized.includes('fail') || normalized.includes('cancel')
      ? 'red'
      : normalized.includes('active') || normalized.includes('running') || normalized.includes('starting')
        ? 'blue'
        : 'amber'
  return <span className={`status-pill ${tone}`}><span />{state.replaceAll('_', ' ').toLowerCase()}</span>
}

function ThemeToggle({ theme, setTheme }: { theme: ThemeChoice; setTheme: (choice: ThemeChoice) => void }) {
  const dark = theme === 'dark' || (theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches)
  return <button className="icon-button" aria-label={`Switch to ${dark ? 'light' : 'dark'} theme`} title={`Switch to ${dark ? 'light' : 'dark'} theme`} aria-pressed={dark} onClick={() => setTheme(dark ? 'light' : 'dark')}>
    {dark ? <Sun size={16} /> : <Moon size={16} />}
  </button>
}

function Brand() {
  return <div className="brand-lockup"><div className="brand-mark"><Atom size={17} strokeWidth={1.8} /></div><span>hiraku<span className="brand-studio">studio</span></span></div>
}

function SignIn({ error, theme, setTheme }: { error?: string; theme: ThemeChoice; setTheme: (choice: ThemeChoice) => void }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [register, setRegister] = useState(false)
  const [issue, setIssue] = useState('')
  const [pending, setPending] = useState(false)
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setIssue(''); setPending(true)
    try {
      await api(`/api/v1/auth/${register ? 'register' : 'login'}`, {
        method: 'POST', body: JSON.stringify({ email, password }),
      })
      window.location.reload()
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'Could not sign in')
    } finally { setPending(false) }
  }
  return (
    <main className="auth-screen">
      <div className="auth-theme"><ThemeToggle theme={theme} setTheme={setTheme} /></div>
      <div className="auth-card">
        <Brand />
        <div className="auth-orbit"><div className="orbit-ring ring-one" /><div className="orbit-ring ring-two" /><div className="orbit-core"><Atom size={37} /></div><Sparkles className="orbit-spark" size={16} /></div>
        <p className="eyebrow">A workspace for research</p>
        <h1>Good science<br /><em>moves together.</em></h1>
        <p className="auth-copy">Keep your research, experiments, and compute connected. Work with your team and your own agents, all in one place.</p>
        {(issue || error) && <p className="error-banner">{issue || error}</p>}
        <form className="dialog-form auth-form" onSubmit={submit}>
          <Label htmlFor="auth-email">Email</Label>
          <Input id="auth-email" type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} />
          <Label htmlFor="auth-password">Password</Label>
          <Input id="auth-password" type="password" autoComplete={register ? 'new-password' : 'current-password'} minLength={8} required value={password} onChange={(event) => setPassword(event.target.value)} />
          <Button size="lg" className="auth-button" disabled={pending}>{pending ? 'Please wait…' : register ? 'Create account' : 'Sign in'} <ArrowUpRight size={16} /></Button>
        </form>
        <button className="auth-switch" onClick={() => { setRegister(!register); setIssue('') }}>{register ? 'Already have an account? Sign in' : 'New to Hiraku Studio? Create an account'}</button>
        <p className="auth-foot"><ShieldCheck size={14} /> Passwords are stored as salted hashes</p>
      </div>
      <div className="auth-side-note">Research, with a memory.</div>
    </main>
  )
}

function InviteDialog({ projectId }: { projectId: string }) {
  const [open, setOpen] = useState(false)
  const [role, setRole] = useState<'editor' | 'viewer'>('editor')
  const [url, setUrl] = useState('')
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  async function create() {
    setError(''); setUrl('')
    try {
      const result = await api<{ url: string }>(`/api/v1/projects/${projectId}/invitations`, { method: 'POST', body: JSON.stringify({ role }) })
      setUrl(result.url)
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not create invite') }
  }
  async function copy() { await navigator.clipboard.writeText(url); setCopied(true) }
  return <Dialog open={open} onOpenChange={(next) => { setOpen(next); if (!next) { setUrl(''); setError('') } }}>
    <DialogTrigger asChild><Button variant="outline"><Plus size={15} /> Invite</Button></DialogTrigger>
    <DialogContent><DialogHeader><DialogTitle>Invite a collaborator</DialogTitle><DialogDescription>Create a link that expires in seven days. Anyone with the link can join with your organization sign-in.</DialogDescription></DialogHeader>
      <div className="dialog-form"><Label htmlFor="invite-role">Project access</Label><select id="invite-role" value={role} onChange={(event) => setRole(event.target.value as 'editor' | 'viewer')}><option value="editor">Editor — update records and launch work</option><option value="viewer">Viewer — inspect the project</option></select>
        {url ? <div className="copy-field"><Input readOnly value={url} /><Button size="icon" variant="outline" onClick={copy} aria-label="Copy invite link">{copied ? <Check size={15} /> : <Command size={15} />}</Button></div> : <Button onClick={create}><Plus size={15} /> Create invite link</Button>}{error && <p className="form-error">{error}</p>}
      </div>
    </DialogContent>
  </Dialog>
}

function RunnerDialog({ projectId, onCreated }: { projectId: string; onCreated: () => void }) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [token, setToken] = useState('')
  const [error, setError] = useState('')
  function changeOpen(next: boolean) {
    setOpen(next)
    if (!next) {
      if (token) onCreated()
      setToken(''); setName(''); setError('')
    }
  }
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setError('')
    try {
      const result = await api<{ token: string }>(`/api/v1/projects/${projectId}/runners`, { method: 'POST', body: JSON.stringify({ name, capabilities: ['local-detached'] }) })
      setToken(result.token)
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not register runner') }
  }
  return <Dialog open={open} onOpenChange={changeOpen}>
    <DialogTrigger asChild><Button variant="outline"><Plus size={15} /> Add runner</Button></DialogTrigger>
    <DialogContent><DialogHeader><DialogTitle>Register a runner</DialogTitle><DialogDescription>Runners connect outbound to Studio and keep compute credentials on their machine.</DialogDescription></DialogHeader>
      {token ? <div className="dialog-form"><div className="token-callout"><ShieldCheck size={16} /><div><strong>Save this token now</strong><p>It is shown only once. Keep it in your local secret store.</p></div></div><Input readOnly value={token} onFocus={(event) => event.currentTarget.select()} /><p className="muted-copy"><strong>1. Connect the project and import its local records.</strong> The command prompts for this token.</p><code className="install-command">hiraku-studio connect --project /path/to/project --api-url {window.location.origin} --project-id {projectId}</code><p className="muted-copy"><strong>2. Start the runner.</strong> Leave it running to execute jobs.</p><code className="install-command">HIRAKU_STUDIO_RUNNER_TOKEN=… hiraku-runner --url {window.location.origin} --project /path/to/project</code><Button variant="outline" onClick={() => changeOpen(false)}>Done</Button></div> : <form onSubmit={submit} className="dialog-form"><Label htmlFor="runner-name">Runner name</Label><Input id="runner-name" value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. lab-gpu-01" required />{error && <p className="form-error">{error}</p>}<DialogFooter><Button disabled={!name.trim()}>Create runner token</Button></DialogFooter></form>}
    </DialogContent>
  </Dialog>
}

function JobDialog({ projectId, runners, records, onCreated }: { projectId: string; runners: Runner[]; records: RecordItem[]; onCreated: () => void }) {
  const [open, setOpen] = useState(false)
  const [runnerId, setRunnerId] = useState('')
  const [executor, setExecutor] = useState('local-detached')
  const [recordId, setRecordId] = useState('')
  const [command, setCommand] = useState('python train.py')
  const [error, setError] = useState('')
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setError('')
    try {
      await api(`/api/v1/projects/${projectId}/jobs`, { method: 'POST', body: JSON.stringify({ runner_id: runnerId, executor, record_id: recordId || null, command: command.split(/\s+/).filter(Boolean) }) })
      setOpen(false); onCreated()
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not submit job') }
  }
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild><Button><Plus size={15} /> Run experiment</Button></DialogTrigger>
    <DialogContent><DialogHeader><DialogTitle>Submit an experiment</DialogTitle><DialogDescription>Hiraku sends this command to a connected runner. Arguments are split on spaces.</DialogDescription></DialogHeader>
      <form onSubmit={submit} className="dialog-form"><Label htmlFor="job-command">Command</Label><Input id="job-command" value={command} onChange={(event) => setCommand(event.target.value)} placeholder="python train.py --seed 42" required />
        <Label htmlFor="job-runner">Runner</Label><select id="job-runner" value={runnerId} onChange={(event) => setRunnerId(event.target.value)} required><option value="">Choose a runner</option>{runners.map((runner) => <option key={runner.id} value={runner.id}>{runner.name}{runner.online ? ' · online' : ' · offline'}</option>)}</select>
        <Label htmlFor="job-executor">Compute environment</Label><select id="job-executor" value={executor} onChange={(event) => setExecutor(event.target.value)}><option value="local-detached">Local</option><option value="slurm">Slurm</option><option value="renku">Renku</option><option value="ssh">SSH (runner support required)</option></select>
        <Label htmlFor="job-record">Research record</Label><select id="job-record" value={recordId} onChange={(event) => setRecordId(event.target.value)}><option value="">Unattributed</option>{records.map((record) => <option key={record.id} value={record.id}>{record.title || record.id}</option>)}</select>
        {error && <p className="form-error">{error}</p>}<DialogFooter><Button disabled={!runnerId || !command.trim()}><Send size={15} /> Submit job</Button></DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
}

function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const route = routeFrom(location.pathname)
  const [theme, setTheme] = useTheme()
  const [user, setUser] = useState<User | null>(null)
  const [projects, setProjects] = useState<Project[]>([])
  const [projectId, setProjectId] = useState(route.projectId || localStorage.getItem('hiraku-studio-project') || '')
  const [records, setRecords] = useState<RecordItem[]>([])
  const [jobs, setJobs] = useState<Job[]>([])
  const [runners, setRunners] = useState<Runner[]>([])
  const [chats, setChats] = useState<ResearchChat[]>([])
  const [manualSection, setManualSection] = useState<Section>('Overview')
  const [loading, setLoading] = useState(true)
  const [signedOut, setSignedOut] = useState(false)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [mobileNav, setMobileNav] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [showProjectCreate, setShowProjectCreate] = useState(false)
  const [inviteError, setInviteError] = useState('')
  const [dataProjectId, setDataProjectId] = useState('')
  const [recordsProjectId, setRecordsProjectId] = useState('')
  const [chatsProjectId, setChatsProjectId] = useState('')
  const [syncState, setSyncState] = useState<'connecting' | 'connected' | 'error'>('connecting')
  const [commandOpen, setCommandOpen] = useState(false)

  const loadProjects = useCallback(async () => {
    try {
      const [me, projectList] = await Promise.all([
        api<User>('/api/v1/me'), api<Project[]>('/api/v1/projects'),
      ])
      setUser(me); setProjects(projectList); setSignedOut(false); setError('')
      const active = projectList.find((project) => project.id === route.projectId)
        ?? projectList.find((project) => project.id === projectId)
        ?? projectList[0]
      setProjectId(active?.id ?? '')
      if (!active) setShowProjectCreate(true)
    } catch (issue) {
      if (issue instanceof ApiError && issue.status === 401) setSignedOut(true)
      else setError(issue instanceof Error ? issue.message : 'Studio API is unavailable')
    } finally { setLoading(false) }
  }, [projectId, route.projectId])

  const loadProject = useCallback(async () => {
    if (!projectId) return
    localStorage.setItem('hiraku-studio-project', projectId)
    try {
      const results = await Promise.allSettled([
        api<RecordItem[]>(`/api/v1/projects/${projectId}/records`),
        api<Job[]>(`/api/v1/projects/${projectId}/jobs`),
        api<Runner[]>(`/api/v1/projects/${projectId}/runners`),
        api<ResearchChat[]>(`/api/v1/projects/${projectId}/chats`),
      ])
      const [recordResult, jobResult, runnerResult, chatResult] = results
      if (recordResult.status === 'fulfilled') {
        setRecords(recordResult.value)
        setRecordsProjectId(projectId)
      }
      if (jobResult.status === 'fulfilled') setJobs(jobResult.value)
      if (runnerResult.status === 'fulfilled') setRunners(runnerResult.value)
      if (chatResult.status === 'fulfilled') {
        setChats(chatResult.value)
        setChatsProjectId(projectId)
      }
      const failure = results.find((result) => result.status === 'rejected')
      if (failure?.status === 'rejected') throw failure.reason
      setDataProjectId(projectId)
      setSyncState('connected')
      setError('')
    } catch (issue) {
      setSyncState('error')
      setError(issue instanceof Error ? issue.message : 'Could not load project')
    }
  }, [projectId])

  useEffect(() => { void Promise.resolve().then(loadProjects) }, [loadProjects])
  useEffect(() => {
    if (!user) return
    const match = window.location.pathname.match(/^\/invite\/([^/]+)$/)
    if (!match) return
    void api(`/api/v1/invitations/${encodeURIComponent(match[1])}/redeem`, { method: 'POST' })
      .then(() => { window.history.replaceState({}, '', '/'); void loadProjects() })
      .catch((issue) => setInviteError(issue instanceof Error ? issue.message : 'Invitation could not be redeemed'))
  }, [loadProjects, user])
  useEffect(() => { void Promise.resolve().then(loadProject) }, [loadProject])
  useEffect(() => {
    if (!projectId) return
    const timer = window.setInterval(() => { void loadProject() }, 8000)
    return () => window.clearInterval(timer)
  }, [loadProject, projectId])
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

  const project = projects.find((item) => item.id === projectId)
  const section: Section = route.section === 'records' ? 'Records' : route.section === 'chats' ? 'Chats' : manualSection
  const visibleRecords = useMemo(() => records.filter((item) => `${item.title ?? ''} ${item.id} ${item.type} ${item.tags?.join(' ') ?? ''}`.toLowerCase().includes(search.toLowerCase())), [records, search])
  const pageRecord = route.recordId ? records.find((record) => record.id === route.recordId) : undefined
  const pageChat = route.chatId ? chats.find((chat) => chat.id === route.chatId) : undefined
  const pageSessionId = new URLSearchParams(location.search).get('session')
  const primarySession = pageChat?.sessions.find((session) => session.id === pageChat.primary_session_id)
  const pageSession = pageChat?.sessions.find((session) => session.id === pageSessionId)
    ?? primarySession
  const activeJobs = jobs.filter((job) => ['queued', 'dispatched', 'active', 'running'].includes(job.state.toLowerCase())).length

  function goToSection(destination: Section) {
    setManualSection(destination)
    setMobileNav(false)
    if (!projectId) return
    if (destination === 'Records') navigate(recordsPath(projectId))
    else if (destination === 'Chats') navigate(chatsPath(projectId))
    else if (route.section) navigate(projectPath(projectId))
  }

  function changeProject(id: string) {
    setProjectId(id)
    if (route.section === 'records') navigate(recordsPath(id))
    if (route.section === 'chats') navigate(chatsPath(id))
  }

  function openRecord(record: RecordItem) {
    if (project) navigate(recordPath(project.id, record.id))
  }

  function openChat(chat: ResearchChat, session: Session) {
    if (project) navigate(chatPath(project.id, chat.id, session.id))
  }

  async function createChat(input: { title: string; objective: string; runner_id: string; agent: string }) {
    if (!project) return
    const chat = await api<ResearchChat>(`/api/v1/projects/${project.id}/chats`, {
      method: 'POST', body: JSON.stringify(input),
    })
    setChats((current) => [chat, ...current.filter((item) => item.id !== chat.id)])
    if (chat.primary_session_id) navigate(chatPath(project.id, chat.id, chat.primary_session_id))
    else navigate(chatsPath(project.id))
  }

  if (loading) return <div className="workspace-skeleton" role="status"><span className="sr-only">Opening your workspace…</span><aside aria-hidden="true"><i className="skeleton-brand" /><i className="skeleton-project" /><i className="skeleton-nav" /><i className="skeleton-nav" /><i className="skeleton-nav" /><i className="skeleton-nav" /></aside><main aria-hidden="true"><i className="skeleton-topbar" /><i className="skeleton-heading" /><div className="skeleton-stats"><i /><i /><i /><i /></div><div className="skeleton-panels"><i /><i /></div></main></div>
  if (signedOut) return <SignIn error={error || undefined} theme={theme} setTheme={setTheme} />
  if (!user) return <SignIn error={error || 'Connect to a configured Studio control plane.'} theme={theme} setTheme={setTheme} />

  function createdProject(newProject: Project) {
    const normalized = { ...newProject, created_at: newProject.created_at ?? new Date().toISOString() }
    setProjects((list) => [normalized, ...list]); setProjectId(newProject.id); setManualSection('Overview'); setShowProjectCreate(false)
    navigate(projectPath(newProject.id))
  }

  return (
    <div className="studio-shell">
      <aside id="project-sidebar" className={cn('sidebar', mobileNav && 'sidebar-open', sidebarCollapsed && 'sidebar-collapsed')}>
        <div className="sidebar-head"><Brand /><button className="icon-button collapse-nav" aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!sidebarCollapsed} aria-controls="project-sidebar" onClick={() => setSidebarCollapsed((collapsed) => !collapsed)}>{sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}</button><button className="icon-button close-nav" onClick={() => setMobileNav(false)} aria-label="Close navigation"><X size={17} /></button></div>
        <div className="project-picker">
          <div className="project-avatar">{project?.name.slice(0, 1).toUpperCase() || 'H'}</div>
          <select aria-label="Choose project" value={projectId} onChange={(event) => changeProject(event.target.value)}>
            {projects.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            {!projects.length && <option value="">No projects yet</option>}
          </select><ChevronDown size={13} />
        </div>
        <button aria-label="New project" title="New project" className="nav-new-project" onClick={() => setShowProjectCreate(true)}><Plus size={14} /><span>New project</span></button>
        {navGroups.map(({ label: group, items }) => <nav className="main-nav" aria-label={`${group} navigation`} key={group}><span className="sidebar-section-label">{group}</span>{items.map(({ section: destination, label, icon: Icon }) => <button key={destination} aria-label={label} title={label} aria-current={section === destination ? 'page' : undefined} className={cn('nav-link', section === destination && 'nav-active')} onClick={() => goToSection(destination)}><Icon size={16} /><span>{label}</span>{destination === 'Jobs' && activeJobs > 0 && <span className="nav-count">{activeJobs}</span>}</button>)}{group === 'Workspace' && <span className="workflow-nav-icon" role="img" aria-label="Workflows" title="Workflows"><Workflow size={16} /><span>Workflows</span></span>}</nav>)}
        <div className="sidebar-spacer" />
        <div className="compute-card" title={`${runners.filter((runner) => runner.online).length} runners online`}><div className="compute-card-head"><span className={cn('compute-dot', !runners.some((runner) => runner.online) && 'compute-dot-offline')} /><span>Compute</span></div><p>{runners.filter((runner) => runner.online).length} runner{runners.filter((runner) => runner.online).length === 1 ? '' : 's'} online</p><div className="runner-mini-list">{runners.filter((runner) => runner.online).slice(0, 2).map((runner) => <span key={runner.id}><Cpu size={12} />{runner.name}</span>)}{!runners.some((runner) => runner.online) && <span className="no-runner">No active runners</span>}</div><button onClick={() => goToSection('Compute')}>Manage compute <ChevronRight size={13} /></button></div>
        <Separator className="sidebar-separator" />
        <div className="profile-row"><Avatar className="profile-avatar"><AvatarFallback>{initials(user.name || user.email)}</AvatarFallback></Avatar><div className="profile-meta"><strong>{user.name || user.email}</strong><span>{project?.role ?? 'Researcher'}</span></div><button className="icon-button" aria-label="Sign out" onClick={() => void api('/api/v1/auth/logout', { method: 'POST' }).then(() => { setUser(null); setSignedOut(true) })}><LogOut size={15} /></button></div>
      </aside>
      {mobileNav && <button aria-label="Close menu" className="mobile-scrim" onClick={() => setMobileNav(false)} />}
      <main className="main-area">
        <header className="topbar">
          <div className="breadcrumbs"><button className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setMobileNav(true)}><Menu size={18} /></button><span className="crumb-muted">Projects</span><ChevronRight size={13} /><strong>{project?.name ?? 'Select a project'}</strong><span className="crumb-sep">/</span><span>{route.isNewChat ? 'New chat' : route.recordId ? pageRecord?.title ?? route.recordId : pageChat?.title ?? section}</span></div>
          <div className="topbar-actions"><button className="command-trigger" onClick={() => setCommandOpen(true)}><Search size={14} /> <span>Jump to…</span><kbd>⌘ K</kbd></button><div className={cn('connection-state', syncState === 'error' && 'connection-error', syncState === 'connecting' && 'connection-pending')} role="status"><span /> {syncState === 'error' ? 'Connection issue' : syncState === 'connecting' ? 'Connecting' : 'Connected'}</div><ThemeToggle theme={theme} setTheme={setTheme} /><button className="icon-button" aria-label="Help"><CircleHelp size={16} /></button><Avatar className="top-avatar"><AvatarFallback>{initials(user.name || user.email)}</AvatarFallback></Avatar></div>
        </header>

        <motion.div key={`${location.pathname}${location.search}`} className="page-scroll" initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.16 }}>
          {inviteError && <div className="inline-error"><span>{inviteError}</span><button onClick={() => setInviteError('')}><X size={14} /> Dismiss</button></div>}
          {error && <div className="inline-error" role="alert"><span>{error}</span><button onClick={() => void loadProject()}><Activity size={14} /> Retry</button></div>}
          {!project ? <EmptyProjects onCreate={() => setShowProjectCreate(true)} /> : <>
            {section === 'Records' ? recordsProjectId !== project.id ? <section className="project-data-state" role="status"><LoaderCircle className="spin" size={18} /><div><strong>{error ? 'Records are unavailable' : 'Loading research records'}</strong><span>{error || `Connecting to ${project.name}…`}</span></div><Button variant="outline" size="sm" onClick={() => void loadProject()}>Retry</Button></section> : route.recordId ? pageRecord ? <RecordDetailPage record={pageRecord} records={records} onBack={() => navigate(recordsPath(project.id))} onRecord={openRecord} /> : <section className="project-data-state" role="alert"><div><strong>Record not found</strong><span>{route.recordId} is not in this project.</span></div><Button variant="outline" onClick={() => navigate(recordsPath(project.id))}>All records</Button></section> : <RecordsPage records={visibleRecords} search={search} setSearch={setSearch} onRecord={openRecord} /> : section === 'Chats' ? chatsProjectId !== project.id ? <section className="project-data-state" role="status"><LoaderCircle className="spin" size={18} /><div><strong>{error ? 'Chats are unavailable' : 'Loading private chats'}</strong><span>{error || `Connecting to ${project.name}…`}</span></div><Button variant="outline" size="sm" onClick={() => void loadProject()}>Retry</Button></section> : route.isNewChat ? <ChatCreatePage runners={runners} onBack={() => navigate(chatsPath(project.id))} onCreate={createChat} /> : route.chatId ? pageChat && pageSession && primarySession ? <ChatSessionPage primarySession={primarySession} title={pageChat.title} description={pageChat.objective} status={primarySession.status} runner={runners.find((item) => item.id === primarySession.runner_id)?.name ?? 'Runner unavailable'} worktree={primarySession.worktree_path} delegatedAgents={pageChat.sessions.filter((session) => session.parent_session_id)} selectedAgent={pageSession.parent_session_id ? pageSession : undefined} selectedAgentRunner={pageSession.parent_session_id ? runners.find((item) => item.id === pageSession.runner_id)?.name : undefined} selectedAgentWorktree={pageSession.parent_session_id ? pageSession.worktree_path : undefined} selectedAgentContent={pageSession.parent_session_id ? <SessionChat key={pageSession.id} projectId={project.id} session={pageSession} chatId={pageChat.id} /> : undefined} onCloseAgent={() => openChat(pageChat, primarySession)} onOpenAgent={(session) => openChat(pageChat, session)} onStopAgent={async (session) => { await api(`/api/v1/projects/${project.id}/sessions/${session.id}/cancel`, { method: 'POST' }); await loadProject() }} onBack={() => navigate(chatsPath(project.id))}><SessionChat key={primarySession.id} projectId={project.id} session={primarySession} chatId={pageChat.id} /></ChatSessionPage> : <section className="project-data-state" role="alert"><div><strong>Chat session not found</strong><span>This private chat or agent session is unavailable.</span></div><Button variant="outline" onClick={() => navigate(chatsPath(project.id))}>All chats</Button></section> : <ChatsPage chats={chats} onCreate={() => navigate(`${chatsPath(project.id)}/new`)} onOpen={openChat} stopAction={(_chat, session) => <StopSessionButton projectId={project.id} session={session} onStopped={() => void loadProject()} />} deleteAction={(chat, disabled) => <DeleteChatButton projectId={project.id} chat={chat} disabled={disabled} onDeleted={() => void loadProject()} />} /> : dataProjectId !== project.id ? <section className="project-data-state" role="status"><LoaderCircle className="spin" size={18} /><div><strong>{error ? 'Project data is unavailable' : 'Loading project data'}</strong><span>{error ? 'Summary values are hidden until all project data is available.' : `Connecting to ${project.name}…`}</span></div>{error && <Button variant="outline" size="sm" onClick={() => void loadProject()}>Retry</Button>}</section> : <>
            {section === 'Overview' && <Overview project={project} records={records} jobs={jobs} chats={chats} runners={runners} setSection={goToSection} onRecord={openRecord} onRefresh={() => void loadProject()} />}
            {section === 'Jobs' && <JobsPage jobs={jobs} runners={runners} projectId={project.id} records={records} refresh={() => void loadProject()} />}
            {section === 'Leaderboards' && <LeaderboardsPage key={project.id} projectId={project.id} />}
            {section === 'Team' && <TeamPage projectId={project.id} role={project.role} />}
            {section === 'Compute' && <ComputePage projectId={project.id} runners={runners} refresh={() => void loadProject()} role={project.role} />}
            {section === 'Settings' && <SettingsPage projects={projects} project={project} onProjectChange={changeProject} theme={theme} setTheme={setTheme} setSection={goToSection} />}
            </>}
          </>}
        </motion.div>
      </main>

      <Dialog open={commandOpen} onOpenChange={setCommandOpen}><DialogContent className="command-dialog"><DialogHeader><DialogTitle>Go to</DialogTitle><DialogDescription>Search project, workspace, and administration views.</DialogDescription></DialogHeader><CommandMenu label="Studio navigation"><CommandMenu.Input autoFocus aria-label="Search Studio navigation" placeholder="Type a view name…" /><CommandMenu.List className="command-list"><CommandMenu.Empty>No matching views.</CommandMenu.Empty>{commandEntries.map(({ label, section: destination, icon: Icon }) => <CommandMenu.Item key={label} value={label} onSelect={() => { goToSection(destination); setCommandOpen(false) }}><Icon size={16} />{label}<kbd>Enter</kbd></CommandMenu.Item>)}</CommandMenu.List></CommandMenu></DialogContent></Dialog>
      <Dialog open={showProjectCreate} onOpenChange={setShowProjectCreate}><DialogContent className="project-dialog-content"><DialogHeader><DialogTitle>Create a research project</DialogTitle><DialogDescription>Give your team a shared place for scientific records and experiments.</DialogDescription></DialogHeader><ProjectCreateForm onCreated={createdProject} /></DialogContent></Dialog>
    </div>
  )
}

function EmptyProjects({ onCreate }: { onCreate: () => void }) {
  return <div className="empty-projects"><div className="empty-icon"><FolderKanban size={26} /></div><p className="eyebrow">A fresh start</p><h1>Start with a question.</h1><p>Create a project to bring records, people, and experiments together.</p><Button onClick={onCreate}><Plus size={15} /> Create your first project</Button></div>
}

function ProjectCreateForm({ onCreated }: { onCreated: (project: Project) => void }) {
  const [name, setName] = useState('')
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  async function submit(event: React.FormEvent) {
    event.preventDefault(); setPending(true); setError('')
    try { onCreated(await api<Project>('/api/v1/projects', { method: 'POST', body: JSON.stringify({ name }) })); setName('') }
    catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not create project') }
    finally { setPending(false) }
  }
  return <form onSubmit={submit} className="dialog-form"><Label htmlFor="first-project">Project name</Label><Input id="first-project" autoFocus value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Protein structure study" required />{error && <p className="form-error">{error}</p>}<DialogFooter><Button disabled={pending || !name.trim()}>{pending && <LoaderCircle className="spin" size={15} />} Create project</Button></DialogFooter></form>
}

function SettingsPage({ projects, project, onProjectChange, theme, setTheme, setSection }: {
  projects: Project[]; project: Project; onProjectChange: (id: string) => void
  theme: ThemeChoice; setTheme: (choice: ThemeChoice) => void; setSection: (section: Section) => void
}) {
  return <div className="settings-page">
    <PageHeading eyebrow="WORKSPACE" title="Settings" description="Manage your workspace and appearance." />
    <h2>General</h2>
    <Card className="panel-card settings-card"><CardHeader className="panel-heading"><div><CardTitle>Current project</CardTitle><CardDescription>Choose which project is open in this workspace.</CardDescription></div><FolderKanban size={17} className="heading-icon" /></CardHeader><CardContent><select aria-label="Current project" value={project.id} onChange={(event) => onProjectChange(event.target.value)}>{projects.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></CardContent></Card>
    <h2>Appearance</h2>
    <Card className="panel-card settings-card"><CardHeader className="panel-heading"><div><CardTitle>Theme</CardTitle><CardDescription>Choose how Hiraku Studio looks on this device.</CardDescription></div><Sun size={17} className="heading-icon" /></CardHeader><CardContent><select aria-label="Theme" value={theme} onChange={(event) => setTheme(event.target.value as ThemeChoice)}><option value="system">Use system setting</option><option value="light">Light</option><option value="dark">Dark</option></select></CardContent></Card>
    <h2>Administration</h2>
    <Card className="panel-card settings-card"><CardContent className="settings-links"><button onClick={() => setSection('Team')}><Users size={16} /><span><strong>Team</strong><small>Manage project members and invitations.</small></span><ChevronRight size={15} /></button><button onClick={() => setSection('Compute')}><Cpu size={16} /><span><strong>Compute backends</strong><small>Manage runners connected to this project.</small></span><ChevronRight size={15} /></button></CardContent></Card>
  </div>
}

function Overview({ project, records, jobs, chats, runners, setSection, onRecord, onRefresh }: {
  project: Project; records: RecordItem[]; jobs: Job[]; chats: ResearchChat[]; runners: Runner[]
  setSection: (section: Section) => void; onRecord: (record: RecordItem) => void; onRefresh: () => void
}) {
  const recentRecords = [...records].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 5)
  const recentJobs = [...jobs].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 4)
  const jobStates = [...new Set(jobs.map((job) => job.state.toLowerCase()))]
    .map((state) => ({ state, count: jobs.filter((job) => job.state.toLowerCase() === state).length }))
  return <>
    <PageHeading eyebrow="PROJECT OVERVIEW" title={project.name} description={`${project.role} · created ${new Date(project.created_at).toLocaleDateString()}`} action={<Button variant="outline" onClick={onRefresh}><Activity size={15} /> Refresh</Button>} />
    <div className="stats-grid">
      <StatCard label="Research records" value={records.length} detail="Ideas, methods & findings" icon={BookOpen} tone="mint" />
      <StatCard label="Experiments running" value={jobs.filter((job) => ['active', 'running', 'dispatched'].includes(job.state.toLowerCase())).length} detail={`${jobs.length} total submissions`} icon={FlaskConical} tone="blue" />
      <StatCard label="Completed jobs" value={jobs.filter((job) => job.state.toLowerCase() === 'completed').length} detail="Across connected runners" icon={Check} tone="lavender" />
      <StatCard label="Team & runners" value={runners.length} detail={`${runners.filter((runner) => runner.online).length} online now`} icon={Network} tone="peach" />
    </div>
    <Group className="overview-grid overview-resizable" orientation="horizontal" defaultLayout={{ records: 60, activity: 40 }}>
      <Panel id="records" minSize="35%"><Card className="panel-card recent-panel"><CardHeader className="panel-heading"><div><CardTitle>Research records</CardTitle><CardDescription>All records in this project</CardDescription></div><Button variant="ghost" size="sm" onClick={() => setSection('Records')}>Open records <ArrowUpRight size={13} /></Button></CardHeader><CardContent className="panel-content">
        {recentRecords.length ? <div className="record-list">{recentRecords.map((record, index) => <button className="record-row" key={record.id} onClick={() => onRecord(record)}><div className={`record-glyph glyph-${index % 4}`}>{record.type.slice(0, 1).toUpperCase()}</div><div className="record-row-main"><strong>{record.title || record.id}</strong><span>{record.id} <i>·</i> {record.type}</span></div><StatusPill state={record.status} /><span className="row-time">{timeAgo(record.updated_at)}</span><ChevronRight size={14} /></button>)}</div> : <EmptyInline icon={BookOpen} title="No research records yet" copy="Records give findings and experiments a shared context." action="Browse records" onClick={() => setSection('Records')} />}
      </CardContent></Card></Panel>
      <ResizeHandle className="overview-resize-handle" aria-label="Resize overview panels" />
      <Panel id="activity" minSize="30%"><Card className="panel-card activity-panel"><CardHeader className="panel-heading"><div><CardTitle>Recent activity</CardTitle><CardDescription>What's happening in the project</CardDescription></div><Activity size={16} className="heading-icon" /></CardHeader><CardContent className="panel-content">
        {!!jobStates.length && <div className="job-state-chart" role="img" aria-label="Jobs by status"><ResponsiveContainer width="100%" height={130}><BarChart data={jobStates} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border-subtle)" /><XAxis dataKey="state" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: 'var(--text-muted)' }} /><YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: 'var(--text-muted)' }} /><Tooltip /><Bar dataKey="count" name="Jobs" fill="var(--state-running)" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></div>}
        {recentJobs.length ? <div className="activity-list">{recentJobs.map((job) => <div key={job.id} className="activity-row"><div className="activity-icon"><TerminalSquare size={15} /></div><div className="activity-main"><strong>{job.command.join(' ')}</strong><span>{job.record_id || 'Unattributed'} · {job.executor}</span></div><StatusPill state={job.state} /><span className="row-time">{timeAgo(job.updated_at)}</span></div>)}</div> : <EmptyInline icon={Activity} title="No experiments yet" copy="Run a command through one of your connected compute runners." action="Explore jobs" onClick={() => setSection('Jobs')} />}
      </CardContent></Card></Panel>
    </Group>
    <div className="lower-grid">
      <Card className="panel-card focus-card"><CardHeader className="panel-heading"><div><CardTitle>Project activity</CardTitle><CardDescription>Current totals from shared project data</CardDescription></div></CardHeader><CardContent className="activity-summary"><div><span>Records</span><strong>{records.length.toLocaleString()}</strong></div><div><span>Experiment jobs</span><strong>{jobs.length.toLocaleString()}</strong></div><div><span>Active jobs</span><strong>{jobs.filter((job) => ['queued', 'dispatched', 'active', 'running'].includes(job.state.toLowerCase())).length.toLocaleString()}</strong></div></CardContent></Card>
      <Card className="panel-card agent-card"><CardHeader className="panel-heading"><div><CardTitle>Chats</CardTitle><CardDescription>Private research conversations</CardDescription></div><Sparkles size={16} className="heading-icon" /></CardHeader><CardContent className="agent-card-body">{chats.length ? chats.slice(0, 2).map((chat) => <div className="session-mini" key={chat.id}><Avatar className="agent-avatar"><AvatarFallback>{chat.title.slice(0, 1).toUpperCase()}</AvatarFallback></Avatar><div><strong>{chat.title}</strong><span>{timeAgo(chat.updated_at)}</span></div><span className="nav-count">{chat.sessions.length}</span></div>) : <div className="agent-empty"><div className="agent-orbit"><Sparkles size={17} /></div><p>No chats yet</p><span>Start a research conversation.<br />Your chat stays yours.</span></div>}<div className="agent-card-footer"><span><ShieldCheck size={13} /> Private chats</span><Button variant="outline" size="sm" onClick={() => setSection('Chats')}>Open chats</Button></div></CardContent></Card>
    </div>
  </>
}

function StatCard({ label, value, detail, icon: Icon, tone }: { label: string; value: number; detail: string; icon: typeof Atom; tone: string }) {
  return <Card className="stat-card"><CardContent><div className={`stat-icon ${tone}`}><Icon size={17} /></div><div className="stat-number">{value.toLocaleString()}</div><div className="stat-label">{label}</div><div className="stat-detail">{detail}</div></CardContent></Card>
}

function EmptyInline({ icon: Icon, title, copy, action, onClick }: { icon: typeof Atom; title: string; copy: string; action: string; onClick: () => void }) {
  return <div className="empty-inline"><div><Icon size={18} /></div><strong>{title}</strong><p>{copy}</p><Button variant="outline" size="sm" onClick={onClick}>{action} <ArrowUpRight size={13} /></Button></div>
}

function RecordsPage({ records, search, setSearch, onRecord }: { records: RecordItem[]; search: string; setSearch: (value: string) => void; onRecord: (record: RecordItem) => void }) {
  const [filter, setFilter] = useState('all')
  const shown = filter === 'all' ? records : records.filter((record) => record.type.toLowerCase() === filter)
  const types = [...new Set(records.map((record) => record.type.toLowerCase()))]
  return <><PageHeading eyebrow="SCIENTIFIC MEMORY" title="Research records" description="Ideas, methods, decisions, and findings that carry your work forward." />
    <div className="record-browser">
      <div className="record-browser-tools"><div className="search-field"><Search size={15} /><Input aria-label="Search records" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search records…" /></div><label className="sr-only" htmlFor="record-type">Filter by record type</label><select id="record-type" className="toolbar-select" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All types ({records.length})</option>{types.map((type) => <option key={type} value={type}>{type}</option>)}</select><span className="record-count">{shown.length} {shown.length === 1 ? 'record' : 'records'}</span></div>
      {shown.length ? <div className="record-list" aria-label="Research records">{shown.map((record) => <button className="record-list-row" key={record.id} onClick={() => onRecord(record)}><span className="record-list-main"><strong>{record.title || record.id}</strong><span className="record-list-path">{record.id}</span>{record.description && <span className="record-list-description">{record.description}</span>}</span><span className="record-list-meta"><span className="type-chip">{record.type}</span><StatusPill state={record.status} /><span className="table-time" title={new Date(record.updated_at).toLocaleString()}>{timeAgo(record.updated_at)}</span><ChevronRight size={15} aria-hidden="true" /></span></button>)}</div> : <div className="record-empty"><BookOpen size={18} /><strong>{records.length ? 'No matching records' : 'No research records yet'}</strong><span>{records.length ? 'Try another search or record type.' : 'Create a record with Hiraku CLI or MCP and it will appear here.'}</span></div>}
    </div>
  </>
}

function DeleteChatButton({ projectId, chat, disabled, onDeleted }: { projectId: string; chat: ResearchChat; disabled: boolean; onDeleted: () => void }) {
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [deleting, setDeleting] = useState(false)
  async function remove() {
    setDeleting(true); setError('')
    try {
      await api(`/api/v1/projects/${projectId}/chats/${chat.id}`, { method: 'DELETE' })
      setOpen(false); onDeleted()
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Could not delete chat')
    } finally { setDeleting(false) }
  }
  return <>
    <Button variant="ghost" size="icon" aria-label={`Delete ${chat.title}`} title={disabled ? 'Cancel or finish agents before deleting' : `Delete ${chat.title}`} disabled={disabled} onClick={() => setOpen(true)}><Trash2 size={15} /></Button>
    <Dialog open={open} onOpenChange={setOpen}><DialogContent><DialogHeader><DialogTitle>Delete “{chat.title}”?</DialogTitle><DialogDescription>This permanently deletes the chat, its messages, and its agent session history. Worktree files remain on the runner.</DialogDescription></DialogHeader>{error && <p className="form-error" role="alert">{error}</p>}<DialogFooter><Button variant="outline" disabled={deleting} onClick={() => setOpen(false)}>Keep chat</Button><Button variant="destructive" disabled={deleting} onClick={() => void remove()}><Trash2 size={14} />{deleting ? 'Deleting…' : 'Delete chat'}</Button></DialogFooter></DialogContent></Dialog>
  </>
}

function StopSessionButton({ projectId, session, onStopped }: { projectId: string; session: Session; onStopped: () => void }) {
  const [stopping, setStopping] = useState(false)
  const [error, setError] = useState('')
  async function stop() {
    setStopping(true); setError('')
    try {
      await api(`/api/v1/projects/${projectId}/sessions/${session.id}/cancel`, { method: 'POST' })
      onStopped()
    } catch (problem) {
      setStopping(false)
      setError(problem instanceof Error ? problem.message : 'Could not stop agent')
    }
  }
  return <span className="stop-session-action">
    <Button variant="ghost" size="icon" aria-label={stopping ? `Stopping ${session.agent} session` : `Stop ${session.agent} session`} title={stopping ? 'Waiting for runner confirmation' : 'Stop active agent'} disabled={stopping} onClick={() => void stop()}>
      {stopping ? <LoaderCircle className="spin" size={15} /> : <CircleStop size={15} />}
    </Button>
    {error && <span className="stop-session-error" role="alert">{error}</span>}
  </span>
}

type ChatMessage = ThreadMessageLike & { id: string; createdAt: Date }
type ACPToolPart = { type: 'tool-call'; toolCallId: string; toolName: string; args: Record<string, unknown>; argsText: string; result?: unknown; isError?: boolean; isPreliminary?: boolean }
type ACPMessagePart = { type: 'text'; text: string } | ACPToolPart

function SessionChat({ projectId, session, chatId }: { projectId: string; session: Session; chatId: string }) {
  const [events, setEvents] = useState<SessionEvent[]>([])
  const [storedMessages, setStoredMessages] = useState<StoredChatMessage[]>([])
  const [optimistic, setOptimistic] = useState<ChatMessage[]>([])
  const [isRunning, setIsRunning] = useState(false)
  const [error, setError] = useState('')
  const [selectedNativeId, setSelectedNativeId] = useState<string | null>(null)
  const [stoppingNativeIds, setStoppingNativeIds] = useState<Set<string>>(() => new Set())
  const lastEventId = useRef(0)
  const pendingPromptIds = useRef(new Set<string>())
  const base = `/api/v1/projects/${projectId}/sessions/${session.id}`
  const chatBase = `/api/v1/projects/${projectId}/chats/${chatId}`

  useEffect(() => {
    let active = true
    let polling = false
    const poll = async () => {
      if (!active || polling) return
      polling = true
      try {
        const messages = await api<StoredChatMessage[]>(`${chatBase}/messages`)
        if (!active) return
        setStoredMessages(messages.filter((message) => message.session_id === session.id))
      } catch (problem) { if (active) setError(problem instanceof Error ? problem.message : 'Could not load chat messages') }
      finally { polling = false }
    }
    const stream = new EventSource(`${base}/events/stream?after=${lastEventId.current}`, { withCredentials: true })
    stream.onmessage = (message) => {
      const id = Number(message.lastEventId)
      if (!id || id <= lastEventId.current) return
      const event = { id, ...JSON.parse(message.data) } as SessionEvent
      lastEventId.current = id
      setEvents((current) => [...current, event])
      if (['prompt_complete', 'error'].includes(event.kind) && event.payload.client_id) {
        pendingPromptIds.current.delete(event.payload.client_id)
        setIsRunning(pendingPromptIds.current.size > 0)
      }
    }
    void poll()
    const timer = window.setInterval(() => { void poll() }, 1000)
    return () => { active = false; stream.close(); window.clearInterval(timer) }
  }, [base, chatBase, session.id, session.parent_session_id])

  const onNew = useCallback(async (message: AppendMessage) => {
    const text = message.content.flatMap((part) => part.type === 'text' ? [part.text] : []).join('\n').trim()
    if (!text) return
    const clientId = crypto.randomUUID()
    setError('')
    pendingPromptIds.current.add(clientId)
    setIsRunning(true)
    setOptimistic((current) => [...current, { id: clientId, role: 'user', content: text, createdAt: new Date() }])
    try {
      const saved = await api<{ id: string }>(`${chatBase}/messages`, { method: 'POST', body: JSON.stringify({ text, client_id: clientId, session_id: session.id }) })
      setOptimistic((current) => current.map((item) => item.id === clientId ? { ...item, id: saved.id } : item))
    } catch (problem) {
      pendingPromptIds.current.delete(clientId)
      setIsRunning(pendingPromptIds.current.size > 0)
      setError(problem instanceof Error ? problem.message : 'Could not send prompt')
    }
  }, [chatBase, session.id])

  const onCancel = useCallback(async () => {
    try { await api(`${base}/cancel`, { method: 'POST' }) }
    catch (problem) { setError(problem instanceof Error ? problem.message : 'Could not cancel session') }
    finally { pendingPromptIds.current.clear(); setIsRunning(false) }
  }, [base])

  const acpReplies = useMemo(() => {
    const replies = new Map<string, { parts: ACPMessagePart[]; tools: Map<string, number>; done: boolean; failed: boolean }>()
    for (const event of events) {
      const payload = event.payload
      if (!payload.client_id || (payload.acp_session_id && payload.acp_session_id !== session.native_session_id)) continue
      const reply = replies.get(payload.client_id) ?? { parts: [], tools: new Map<string, number>(), done: false, failed: false }
      replies.set(payload.client_id, reply)
      if (event.kind === 'prompt_complete' || event.kind === 'error') {
        reply.done = true
        reply.failed = event.kind === 'error'
        continue
      }
      if (event.kind === 'agent_message_chunk') {
        const chunk = contentText(payload.content)
        const last = reply.parts.at(-1)
        if (last?.type === 'text') last.text += chunk
        else if (chunk) reply.parts.push({ type: 'text', text: chunk })
        continue
      }
      if (!['tool_call', 'tool_call_update'].includes(event.kind)) continue
      const tool = (payload.toolCall ?? payload) as Record<string, unknown>
      const id = String(tool.toolCallId ?? payload.toolCallId ?? event.id)
      const index = reply.tools.get(id)
      const previous = index === undefined ? {} : reply.parts[index] as Record<string, unknown>
      const input = tool.rawInput ?? previous.args ?? {}
      const call = {
        type: 'tool-call' as const, toolCallId: id,
        toolName: String(tool.title ?? tool.name ?? previous.toolName ?? 'Tool call'),
        argsText: typeof input === 'string' ? input : JSON.stringify(input, null, 2),
        args: typeof input === 'object' && input !== null ? input : {},
        result: { acpStatus: tool.status ?? (previous.result as { acpStatus?: string } | undefined)?.acpStatus, value: tool.rawOutput ?? tool.content ?? (previous.result as { value?: unknown } | undefined)?.value },
        isError: tool.status === 'failed',
        isPreliminary: !['completed', 'failed'].includes(String(tool.status)),
      } as ACPToolPart
      if (index === undefined) { reply.tools.set(id, reply.parts.length); reply.parts.push(call) }
      else reply.parts[index] = call
    }
    return replies
  }, [events, session.native_session_id])
  const messages = useMemo(() => {
    const clientByUserMessage = new Map(events
      .filter((event) => event.kind === 'prompt' && event.payload.client_id && event.payload.message_id)
      .map((event) => [event.payload.message_id!, event.payload.client_id!]))
    const renderedReplies = new Set<string>()
    let currentClientId: string | undefined
    const persisted = storedMessages.map((message) => {
      if (message.role === 'user') {
        currentClientId = clientByUserMessage.get(message.id)
        return { id: message.id, role: message.role, content: message.content, createdAt: new Date(message.created_at) }
      }
      const clientId = currentClientId
      currentClientId = undefined
      const reply = clientId ? acpReplies.get(clientId) : undefined
      if (!reply?.parts.length) return { id: message.id, role: message.role, content: message.content, createdAt: new Date(message.created_at) }
      renderedReplies.add(clientId!)
      const parts = [...reply.parts]
      const streamedText = parts.filter((part) => part.type === 'text').map((part) => part.text).join('')
      if (streamedText !== message.content) {
        const firstText = parts.findIndex((part) => part.type === 'text')
        const rest: ACPMessagePart[] = parts.filter((part) => part.type !== 'text')
        rest.splice(firstText < 0 ? 0 : Math.min(firstText, rest.length), 0, { type: 'text', text: message.content })
        return { id: message.id, role: message.role, content: rest, status: { type: 'complete' as const }, createdAt: new Date(message.created_at) }
      }
      return { id: message.id, role: message.role, content: parts, status: { type: 'complete' as const }, createdAt: new Date(message.created_at) }
    })
    const storedIds = new Set(storedMessages.map((message) => message.id))
    const pending = [...acpReplies].filter(([id, reply]) => !renderedReplies.has(id) && reply.parts.length).flatMap(([id, reply]) => {
      const content = reply.parts.filter((part) => part.type !== 'text' || !storedMessages.some(
        (message) => message.role === 'assistant' && message.content.includes(part.text),
      ))
      return content.length ? [{
        id: `stream-${id}`,
        role: 'assistant' as const,
        content,
        status: reply.done ? { type: reply.failed ? 'incomplete' as const : 'complete' as const } : { type: 'running' as const },
        createdAt: new Date(),
      }] : []
    })
    return [...persisted, ...optimistic.filter((message) => !storedIds.has(message.id)), ...pending]
  }, [acpReplies, events, optimistic, storedMessages])
  const runtime = useExternalStoreRuntime({ messages, isRunning, convertMessage: (message) => message, onNew, onCancel })
  const pendingPermissions = events.filter(isPermissionRequest).filter((event) => !events.some((reply) => reply.kind === 'permission_response' && reply.payload.permission_id === event.payload.permission_id))
  const nativeSubagents = useMemo(() => {
    const sessions = new Map<string, NativeSubagent>()
    for (const event of events) {
      const payload = event.payload
      if (event.kind !== 'subagent_update' || payload.acp_session_id !== session.native_session_id || !payload.sessionId) continue
      const previous = sessions.get(payload.sessionId) ?? { id: payload.sessionId }
      sessions.set(payload.sessionId, {
        ...previous,
        title: payload.title ?? previous.title,
        description: payload.description ?? previous.description,
        state: 'state' in payload ? payload.state : previous.state,
        capabilities: 'capabilities' in payload ? payload.capabilities : previous.capabilities,
        cwd: 'cwd' in payload ? payload.cwd : previous.cwd,
      })
    }
    return [...sessions.values()]
  }, [events, session.native_session_id])
  const selectedNative = nativeSubagents.find((child) => child.id === selectedNativeId)
  const nativeActivity = useMemo(() => {
    if (!selectedNative) return []
    const rows: { id: string; kind: string; text: string; payload: SessionEventPayload }[] = []
    const chunks = new Map<string, number>()
    const toolCalls = new Map<string, number>()
    for (const event of events) {
      if (event.payload.acp_session_id !== selectedNative.id) continue
      if (['agent_message', 'agent_message_chunk', 'session_message', 'session_message_chunk'].includes(event.kind)) {
        const role = event.kind.startsWith('session_message') ? 'Agent message' : 'Agent'
        const id = `${role}:${event.payload.messageId ?? event.id}`
        const text = contentText(event.payload.content) || event.payload.message || event.payload.text || ''
        const index = chunks.get(id)
        if (index === undefined) {
          chunks.set(id, rows.length)
          rows.push({ id, kind: role, text, payload: event.payload })
        } else if (event.kind.endsWith('_chunk')) rows[index].text += text
        else rows[index].text = text
      } else if (['tool_call', 'tool_call_update'].includes(event.kind)) {
        const id = event.payload.toolCallId ?? String(event.id)
        const index = toolCalls.get(id)
        if (index === undefined) {
          toolCalls.set(id, rows.length)
          rows.push({ id, kind: 'Tool call', text: event.payload.title ?? '', payload: event.payload })
        } else {
          rows[index] = {
            ...rows[index],
            text: event.payload.title ?? rows[index].text,
            payload: { ...rows[index].payload, ...event.payload },
          }
        }
      } else if (['plan_update', 'terminal_update'].includes(event.kind)) {
        rows.push({ id: String(event.id), kind: event.kind.replaceAll('_', ' '), text: event.payload.title ?? '', payload: event.payload })
      }
    }
    return rows
  }, [events, selectedNative])

  async function stopNativeSubagent(child: NativeSubagent) {
    setStoppingNativeIds((current) => new Set(current).add(child.id))
    try {
      await api(`${base}/subagents/${encodeURIComponent(child.id)}/cancel`, { method: 'POST' })
    } catch (problem) {
      setStoppingNativeIds((current) => { const next = new Set(current); next.delete(child.id); return next })
      setError(problem instanceof Error ? problem.message : 'Could not stop subagent')
    }
  }

  function nativeSubagentStatus(child: NativeSubagent) {
    return stoppingNativeIds.has(child.id) && nativeSessionIsActive(child.state?.state)
      ? 'cancel_requested'
      : child.state?.state ?? 'working'
  }

  async function decide(id: string, decision: 'allow' | 'deny') {
    try { await api(`${base}/permissions/${id}`, { method: 'POST', body: JSON.stringify({ decision }) }) }
    catch (problem) { setError(problem instanceof Error ? problem.message : 'Could not send permission decision') }
  }

  return <AssistantRuntimeProvider runtime={runtime}><div className={`assistant-chat-wrap${nativeSubagents.length ? ' has-native-subagents' : ''}`}>
    <div className="assistant-session-main">
    {pendingPermissions.length > 0 && <div className="session-permissions">{pendingPermissions.map((event) => <div className="permission-card" key={event.id}><div className="permission-heading"><ShieldCheck size={17} /><strong>Approval required</strong></div><details><summary>Review requested tool action</summary><pre>{JSON.stringify(event.payload.tool_call, null, 2)}</pre></details><div className="permission-actions"><Button size="sm" onClick={() => void decide(event.payload.permission_id, 'allow')}>Allow</Button><Button size="sm" variant="outline" onClick={() => void decide(event.payload.permission_id, 'deny')}>Deny</Button></div></div>)}</div>}
    {error && <ErrorPrimitive.Root className="form-error chat-error" role="alert"><ErrorPrimitive.Message>{error}</ErrorPrimitive.Message></ErrorPrimitive.Root>}
    <ThreadPrimitive.Root className="assistant-thread"><ThreadPrimitive.Viewport className="assistant-viewport"><AuiIf condition={(state) => state.thread.isEmpty}><div className="assistant-empty"><Sparkles size={19} /><strong>What would you like to work on?</strong><span>Ask your agent to explore records, run code, or plan an experiment.</span><div className="assistant-empty-suggestions"><ThreadPrimitive.Suggestion prompt="Find the project records relevant to my research question and summarize their key methods and findings." send={false}>Find relevant records</ThreadPrimitive.Suggestion><ThreadPrimitive.Suggestion prompt="Compare the recent experiment results and explain the most important differences." send={false}>Compare experiment results</ThreadPrimitive.Suggestion><ThreadPrimitive.Suggestion prompt="Propose a reproducible experiment to test my hypothesis, including a command and useful metrics." send={false}>Plan an experiment</ThreadPrimitive.Suggestion></div></div></AuiIf><div className="assistant-messages"><ThreadPrimitive.Messages>{({ message }) => <MessagePrimitive.Root className={`assistant-message ${message.role === 'user' ? 'from-user' : ''}`}><div className="assistant-message-role">{message.role === 'user' ? 'You' : 'Agent'}</div>{message.role === 'assistant' ? <MessagePrimitive.Parts components={{ Text: ({ text }: { text: string }) => <MarkdownContent>{text}</MarkdownContent>, tools: { Fallback: AgentToolCall } }} /> : <MessagePrimitive.Parts />}{message.role === 'assistant' && <ActionBarPrimitive.Root className="assistant-action-bar" autohide="not-last"><ActionBarPrimitive.ExportMarkdown className="assistant-action" filename={`hiraku-${session.id}.md`} aria-label="Export response as Markdown" title="Export response as Markdown" onExport={(content) => { const url = URL.createObjectURL(new Blob([content], { type: 'text/markdown' })); const link = document.createElement('a'); link.href = url; link.download = `hiraku-${session.id}.md`; link.click(); window.setTimeout(() => URL.revokeObjectURL(url), 0) }}><Download size={14} /><span>Export Markdown</span></ActionBarPrimitive.ExportMarkdown></ActionBarPrimitive.Root>}</MessagePrimitive.Root>}</ThreadPrimitive.Messages></div><ThreadPrimitive.ScrollToBottom className="thread-scroll-bottom" aria-label="Scroll to latest message" title="Scroll to latest message"><ArrowDown size={15} /></ThreadPrimitive.ScrollToBottom><ThreadPrimitive.ViewportFooter className="assistant-viewport-footer"><ComposerPrimitive.Root className="session-composer"><ComposerPrimitive.Input placeholder="Message your agent…" rows={2} /><div><ComposerPrimitive.Cancel className="aui-cancel"><X size={14} /> Cancel</ComposerPrimitive.Cancel><span className="composer-hint">Enter to send · Shift + Enter for newline</span><ComposerPrimitive.Send className="aui-send"><Send size={14} /> Send</ComposerPrimitive.Send></div></ComposerPrimitive.Root></ThreadPrimitive.ViewportFooter></ThreadPrimitive.Viewport>
    </ThreadPrimitive.Root>
    </div>
    {nativeSubagents.length > 0 && <aside className="native-subagent-browser" aria-label="Native subagents">
      <header><div><strong>Child agents</strong><span>{nativeSubagents.length} {nativeSubagents.length === 1 ? 'session' : 'sessions'}</span></div></header>
      <div className="native-subagent-list">{nativeSubagents.map((child) => <article className="native-subagent-row" key={child.id}>
        <button className="native-subagent-select" aria-pressed={selectedNativeId === child.id} onClick={() => setSelectedNativeId(child.id)}>
          <span className="native-subagent-name">{child.title || child.description || 'Research subagent'}</span>
          <span className="native-subagent-description">{child.description || 'ACP child session'}</span>
          <SessionStatus status={nativeSubagentStatus(child)} />
        </button>
        {child.capabilities?.cancel && <Button variant="ghost" size="icon" aria-label={`${stoppingNativeIds.has(child.id) ? 'Stopping' : 'Stop'} ${child.title || 'subagent'}`} title={stoppingNativeIds.has(child.id) ? 'Waiting for runner confirmation' : 'Stop subagent'} disabled={stoppingNativeIds.has(child.id)} onClick={() => void stopNativeSubagent(child)}><CircleStop size={15} /></Button>}
      </article>)}</div>
      {selectedNative ? <section className="native-subagent-inspector" aria-label="Selected subagent activity">
        <header><div><span>Activity</span><strong>{selectedNative.title || 'Subagent session'}</strong></div><Button variant="ghost" size="icon" aria-label="Close selected subagent" onClick={() => setSelectedNativeId(null)}><X size={15} /></Button></header>
        <div className="native-subagent-meta"><SessionStatus status={nativeSubagentStatus(selectedNative)} />{selectedNative.cwd && <code title={selectedNative.cwd}>{selectedNative.cwd}</code>}</div>
        <div className="native-subagent-activity">{nativeActivity.length ? nativeActivity.map((item) => <article key={item.id}><strong>{item.kind}</strong>{item.text && (item.kind === 'Agent' || item.kind === 'Agent message' ? <MarkdownContent>{item.text}</MarkdownContent> : <span>{item.text}</span>)}{(!item.text || !['Agent', 'Agent message'].includes(item.kind)) && <details><summary>Event details</summary><pre>{JSON.stringify(item.payload, null, 2)}</pre></details>}</article>) : <p>Waiting for this agent to report activity.</p>}</div>
      </section> : <p className="native-subagent-hint">Select an agent to inspect its activity.</p>}
    </aside>}
  </div></AssistantRuntimeProvider>
}

function JobsPage({ jobs, runners, projectId, records, refresh }: { jobs: Job[]; runners: Runner[]; projectId: string; records: RecordItem[]; refresh: () => void }) {
  const [search, setSearch] = useState('')
  const [state, setState] = useState('all')
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null)
  const selectedJob = jobs.find((job) => job.id === selectedJobId)
  const states = [...new Set(jobs.map((job) => job.state.toLowerCase()))].sort()
  const shown = jobs.filter((job) => (state === 'all' || job.state.toLowerCase() === state) && `${job.id} ${job.command.join(' ')} ${job.record_id ?? ''} ${job.executor}`.toLowerCase().includes(search.toLowerCase()))
  const columns: ColumnDef<Job>[] = [
    { id: 'command', header: 'Command', cell: ({ row }) => <div className="command-cell"><TerminalSquare size={14} /><code>{row.original.command.join(' ')}</code><span>{row.original.id.slice(0, 8)}</span></div> },
    { id: 'record', header: 'Record', cell: ({ row }) => row.original.record_id ? <span className="type-chip">{row.original.record_id}</span> : <span className="muted-copy">Unattributed</span> },
    { id: 'compute', header: 'Compute', cell: ({ row }) => row.original.executor },
    { id: 'runner', header: 'Runner', cell: ({ row }) => runners.find((runner) => runner.id === row.original.runner_id)?.name ?? '—' },
    { id: 'status', header: 'Status', cell: ({ row }) => <StatusPill state={row.original.state} /> },
    { id: 'logs', header: 'Logs', cell: ({ row }) => <Button variant="outline" size="sm" onClick={() => setSelectedJobId(row.original.id)}>View logs</Button> },
    { id: 'updated', header: 'Updated', cell: ({ row }) => <span className="table-time">{timeAgo(row.original.updated_at)}</span> },
  ]
  return <><PageHeading eyebrow="COMPUTE & EXECUTION" title="Jobs" description="Submit, monitor, and trace scientific work across your compute environments." action={<JobDialog projectId={projectId} runners={runners} records={records} onCreated={refresh} />} />
    <div className="jobs-summary"><div><span className="summary-number">{jobs.length}</span><span>total submissions</span></div><div><span className="summary-number">{jobs.filter((job) => ['queued', 'dispatched', 'active', 'running'].includes(job.state.toLowerCase())).length}</span><span>in progress</span></div><div><span className="summary-number">{jobs.filter((job) => job.state.toLowerCase() === 'completed').length}</span><span>completed</span></div><div><span className="summary-number">{runners.filter((runner) => runner.online).length}</span><span>runners online</span></div></div>
    <Card className="data-card"><div className="data-toolbar"><div><h2 className="toolbar-title">Submission history</h2><p className="toolbar-subtitle">Jobs retain Hiraku IDs and record attribution.</p></div><Button variant="outline" size="sm" onClick={refresh}><Activity size={14} /> Refresh</Button></div><div className="data-toolbar job-filters"><div className="search-field"><Search size={15} /><Input aria-label="Search jobs" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search commands, records, IDs…" /></div><select aria-label="Filter jobs by status" className="toolbar-select" value={state} onChange={(event) => setState(event.target.value)}><option value="all">All statuses</option>{states.map((item) => <option key={item} value={item}>{item.replaceAll('_', ' ')}</option>)}</select></div>{shown.length ? <DataTable columns={columns} data={shown} /> : <div className="table-empty"><TerminalSquare size={20} /><strong>{jobs.length ? 'No matching jobs' : 'No jobs yet'}</strong><span>{jobs.length ? 'Try a different search or status.' : 'Connect a runner, then submit a local, SSH, or Slurm experiment.'}</span>{!jobs.length && <JobDialog projectId={projectId} runners={runners} records={records} onCreated={refresh} />}</div>}</Card>
    <Dialog open={selectedJobId !== null} onOpenChange={(open) => { if (!open) setSelectedJobId(null) }}>
      <DialogContent className="job-logs-dialog"><DialogHeader><DialogTitle>Job logs</DialogTitle><DialogDescription><code>{selectedJob?.command.join(' ')}</code> · {selectedJob?.state}</DialogDescription></DialogHeader>
        {selectedJob?.result?.error && <p className="form-error" role="alert">{selectedJob.result.error}</p>}
        {(['stdout', 'stderr'] as const).map((stream) => <section className="job-log-stream" key={stream}><h3>{stream}</h3><pre>{selectedJob?.result?.logs?.[stream] || 'No output available yet.'}</pre></section>)}
      </DialogContent>
    </Dialog>
  </>
}

function LeaderboardsPage({ projectId }: { projectId: string }) {
  const [leaderboards, setLeaderboards] = useState<LeaderboardInfo[]>([])
  const [selected, setSelected] = useState('')
  const [runs, setRuns] = useState<LeaderboardRun[]>([])
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [loaded, setLoaded] = useState(false)
  const [runsLoaded, setRunsLoaded] = useState(false)
  const [sort, setSort] = useState<{ key: string; descending: boolean }>({ key: 'timestamp', descending: true })
  const [chartMetric, setChartMetric] = useState('')
  const [showDetails, setShowDetails] = useState(false)
  const [showAllRuns, setShowAllRuns] = useState(false)
  const names = leaderboards.map((item) => item.name)
  const leaderboard = leaderboards.find((item) => item.name === selected)
  const discoveredMetrics = [...new Set(runs.flatMap((run) => Object.keys(run.metrics ?? {})))]
  const metricColumns = [...new Set([...(leaderboard?.metrics?.map((metric) => metric.name) ?? []), ...discoveredMetrics])]
  const selectedChartMetric = metricColumns.includes(chartMetric) ? chartMetric : metricColumns[0] ?? ''
  const chartRuns = [...runs]
    .filter((run) => typeof run.metrics?.[selectedChartMetric] === 'number')
    .sort((a, b) => String(a.timestamp ?? '').localeCompare(String(b.timestamp ?? '')))
    .map((run, index) => ({ ...run, chartNumber: index + 1, chartValue: run.metrics?.[selectedChartMetric] as number }))
  const valueFor = (run: Record<string, unknown>, key: string) => key.startsWith('metric:')
    ? ((run.metrics as Record<string, unknown> | undefined)?.[key.slice(7)])
    : run[key]
  const formatMetric = (value: unknown) => typeof value === 'number'
    ? new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 }).format(value)
    : String(value ?? '—')
  const formatTimestamp = (value: unknown) => {
    if (typeof value !== 'string') return '—'
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(date)
  }
  const sortedRuns = sort.key ? [...runs].sort((a, b) => {
    const left = valueFor(a, sort.key) ?? ''
    const right = valueFor(b, sort.key) ?? ''
    const result = typeof left === 'number' && typeof right === 'number'
      ? left - right
      : String(left).localeCompare(String(right), undefined, { numeric: true, sensitivity: 'base' })
    return sort.descending ? -result : result
  }) : runs
  const tableRuns = showAllRuns ? sortedRuns : sortedRuns.slice(0, 10)
  const sortHeader = (key: string, label: string, descendingByDefault = false) => <th key={key} scope="col" aria-sort={sort.key === key ? sort.descending ? 'descending' : 'ascending' : 'none'}><button className="sort-header" onClick={() => setSort((current) => ({ key, descending: current.key === key ? !current.descending : descendingByDefault }))}>{label}<ArrowUpDown size={12} /></button></th>
  useEffect(() => {
    let active = true
    setLoaded(false)
    void api<LeaderboardInfo[]>(`/api/v1/projects/${projectId}/leaderboards`).then((found) => {
      if (!active) return
      setLeaderboards(found)
      setSelected((current) => found.some((item) => item.name === current) ? current : found[0]?.name ?? '')
      setLoaded(true)
    }).catch((issue) => { if (active) { setError(issue instanceof Error ? issue.message : 'Could not load leaderboards'); setLoaded(true) } })
    return () => { active = false }
  }, [projectId, retry])
  useEffect(() => {
    if (!selected) { setRuns([]); setRunsLoaded(true); return }
    let active = true
    setRunsLoaded(false)
    void api<LeaderboardRun[]>(`/api/v1/projects/${projectId}/leaderboards/${encodeURIComponent(selected)}/runs`).then((result) => { if (active) { setRuns(result); setRunsLoaded(true) } }).catch((issue) => { if (active) { setError(issue instanceof Error ? issue.message : 'Could not load runs'); setRunsLoaded(true) } })
    return () => { active = false }
  }, [projectId, selected, retry])
  return <><PageHeading eyebrow="TRACKING & COMPARISON" title="Leaderboards" description="Compare experiment runs from your team's configured tracking sources." action={<Button variant="outline" onClick={() => { setError(''); setRetry((value) => value + 1) }}><Activity size={14} /> Refresh</Button>} />
    {error && <div className="inline-error" role="alert"><span>{error}</span><Button variant="outline" size="sm" onClick={() => { setError(''); setLoaded(false); setRunsLoaded(false); setSelected(''); setRetry((value) => value + 1) }}>Retry</Button></div>}
    {!loaded ? <div className="project-data-state"><LoaderCircle className="spin" size={18} /><span>Loading leaderboards…</span></div> : error ? null : names.length ? <Card className="data-card"><div className="data-toolbar"><div><h2 className="toolbar-title">{selected || 'Runs'}</h2><p className="toolbar-subtitle">{runs.length} normalized runs · {leaderboards.find((item) => item.name === selected)?.source_type}</p></div><select className="toolbar-select" aria-label="Choose leaderboard" value={selected} onChange={(event) => { setRunsLoaded(false); setRuns([]); setShowAllRuns(false); setError(''); setSelected(event.target.value) }}>{names.map((name) => <option key={name} value={name}>{name} · {leaderboards.find((item) => item.name === name)?.source_type}</option>)}</select></div>{!runsLoaded ? <div className="project-data-state"><LoaderCircle className="spin" size={18} /><span>Loading runs…</span></div> : runs.length ? <><div className="leaderboard-controls"><label>Metric trend <select className="toolbar-select" aria-label="Choose chart metric" value={selectedChartMetric} onChange={(event) => setChartMetric(event.target.value)}>{metricColumns.map((metric) => <option key={metric} value={metric}>{metric}</option>)}</select></label><Button variant="outline" size="sm" onClick={() => setShowDetails((shown) => !shown)}>{showDetails ? 'Hide details' : 'Show details'}</Button></div>{chartRuns.length > 0 && <Card className="leaderboard-chart"><div className="chart-heading"><strong>{selectedChartMetric}</strong><span>{chartRuns.length} runs</span></div><ResponsiveContainer width="100%" height={210}><LineChart data={chartRuns}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="chartNumber" type="number" domain={[1, "dataMax"]} tickCount={6} tickFormatter={(value) => `#${value}`} /><YAxis width={64} /><Tooltip labelFormatter={(value) => { const point = chartRuns.find((item) => item.chartNumber === Number(value)); return point ? `${formatTimestamp(point.timestamp)} · ${String(point.id).slice(0, 8)}` : `Run ${value}` }} formatter={(value) => formatMetric(value)} contentStyle={{ backgroundColor: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, color: "var(--popover-foreground)", padding: "10px 12px" }} labelStyle={{ color: "var(--popover-foreground)" }} itemStyle={{ color: "var(--popover-foreground)" }} wrapperStyle={{ outline: "none" }} /><Line type="monotone" dataKey="chartValue" stroke="var(--primary)" strokeWidth={2} dot={false} activeDot={{ r: 4 }} /></LineChart></ResponsiveContainer></Card>}<div className="data-toolbar run-table-heading"><div><h3>Recent runs</h3><p>{showAllRuns ? `Showing all ${runs.length} runs` : `Showing ${Math.min(10, runs.length)} of ${runs.length} runs`}</p></div><Button variant="outline" size="sm" onClick={() => setShowAllRuns((shown) => !shown)}>{showAllRuns ? "Show recent 10" : `Show all ${runs.length}`}</Button></div><div className="table-wrap"><table className="studio-table"><thead><tr>{sortHeader('id', 'Run')}{sortHeader('record_id', 'Record')}{showDetails && <th scope="col">Parameters</th>}{(showDetails ? metricColumns : selectedChartMetric ? [selectedChartMetric] : []).map((key) => sortHeader(`metric:${key}`, key, leaderboard?.metrics?.find((metric) => metric.name === key)?.direction === 'maximize'))}{showDetails && sortHeader('commit', 'Commit')}{sortHeader('timestamp', 'When', true)}</tr></thead><tbody>{tableRuns.map((run, index) => { const url = typeof run.url === 'string' && /^https?:\/\//i.test(run.url) ? run.url : null; const params = (run.params as Record<string, unknown> | undefined) ?? {}; const preview = Object.entries(params).slice(0, 3).map(([key, value]) => `${key}=${String(value)}`).join(', '); return <tr key={String(run.id ?? index)}><td>{url ? <a href={url} target="_blank" rel="noreferrer" title={String(run.id ?? '—')}>{String(run.id ?? '—').slice(0, 12)}…<ArrowUpRight size={12} /></a> : <strong title={String(run.id ?? '—')}>{String(run.id ?? '—').slice(0, 12)}…</strong>}</td><td>{String(run.record_id ?? '—')}</td>{showDetails && <td title={JSON.stringify(params)}>{preview || '—'}</td>}{(showDetails ? metricColumns : selectedChartMetric ? [selectedChartMetric] : []).map((key) => <td className="numeric-cell" key={key}>{formatMetric(((run.metrics as Record<string, unknown>) ?? {})[key])}</td>)}{showDetails && <td><code>{String(run.commit ?? '—').slice(0, 8)}</code></td>}<td title={String(run.timestamp ?? '—')}>{formatTimestamp(run.timestamp)}</td></tr> })}</tbody></table></div></> : <div className="table-empty"><Activity size={20} /><strong>No runs synced yet</strong><span>This source is configured. Runs appear when the connected runner can reach the tracking service.</span></div>}</Card> : <Card className="empty-large leaderboard-empty"><div className="empty-icon"><Activity size={24} /></div><h2>No leaderboards configured</h2><p>Add a definition under <code>hiraku/leaderboards/</code> in the connected project. Keep MLflow or W&amp;B credentials in the runner environment.</p><code>hiraku leaderboard create validation --source mlflow</code></Card>}
  </>
}

function TeamPage({ projectId, role }: { projectId: string; role: string }) {
  const { data: members = [], error, isFetched, refetch } = useQuery({
    queryKey: ['project', projectId, 'members'],
    queryFn: () => api<{ id: string; email: string; name: string; role: string }[]>(`/api/v1/projects/${projectId}/members`),
    staleTime: 30_000,
    retry: false,
  })
  const loaded = isFetched
  const errorMessage = error instanceof Error ? error.message : ''
  return <><PageHeading eyebrow="COLLABORATION" title="Team" description="Manage who can access this project's shared scientific work." action={role === 'owner' ? <InviteDialog projectId={projectId} /> : undefined} />
    {errorMessage && <div className="inline-error" role="alert"><span>{errorMessage}</span><Button variant="outline" size="sm" onClick={() => void refetch()}>Retry</Button></div>}
    <Card className="data-card team-card"><div className="data-toolbar"><div><h2 className="toolbar-title">Project collaborators</h2><p className="toolbar-subtitle">Role-based access to shared scientific state</p></div><Badge variant="secondary">{loaded && !error ? `${members.length} people` : '—'}</Badge></div>{!loaded ? <div className="project-data-state"><LoaderCircle className="spin" size={18} /><span>Loading team…</span></div> : error ? <div className="table-empty"><Users size={20} /><strong>Team data unavailable</strong><span>Retry to check the current project membership.</span></div> : members.length ? <div className="member-list">{members.map((member) => <div className="member-row" key={member.id}><Avatar className="member-avatar"><AvatarFallback>{initials(member.name || member.email)}</AvatarFallback></Avatar><div className="member-main"><strong>{member.name}</strong><span>{member.email}</span></div><span className={`role-pill role-${member.role}`}>{member.role}</span><button className="icon-button" aria-label={`More actions for ${member.name}`}><MoreHorizontal size={16} /></button></div>)}</div> : <div className="table-empty"><Users size={20} /><strong>Just you so far</strong><span>Invite a collaborator to share the project.</span>{role === 'owner' && <InviteDialog projectId={projectId} />}</div>}</Card>
  </>
}

function ComputePage({ projectId, runners, refresh, role }: { projectId: string; runners: Runner[]; refresh: () => void; role: string }) {
  const [runnerToDelete, setRunnerToDelete] = useState<Runner | null>(null)
  const [deleteError, setDeleteError] = useState('')
  const [deleting, setDeleting] = useState(false)
  async function deleteRunner() {
    if (!runnerToDelete) return
    setDeleting(true); setDeleteError('')
    try {
      await api(`/api/v1/projects/${projectId}/runners/${runnerToDelete.id}`, { method: 'DELETE' })
      setRunnerToDelete(null)
      refresh()
    } catch (issue) {
      setDeleteError(issue instanceof Error ? issue.message : 'Could not delete runner')
    } finally { setDeleting(false) }
  }
  return <><PageHeading eyebrow="INFRASTRUCTURE" title="Compute backends" description="Connect runners that provide local, cluster, or remote execution." />
    <Card className="data-card runners-card"><div className="data-toolbar"><div><h2 className="toolbar-title">Connected runners</h2><p className="toolbar-subtitle">Your infrastructure, your credentials</p></div><RunnerDialog projectId={projectId} onCreated={refresh} /></div>{runners.length ? <div className="runner-list">{runners.map((runner) => <div className="runner-row" key={runner.id}><div className="runner-icon"><Cpu size={17} /></div><div className="runner-main"><strong>{runner.name}</strong><span>{runner.capabilities.join(' · ') || 'No capabilities reported'}</span></div><StatusPill state={runner.online ? 'online' : 'offline'} />{(role === 'owner' || role === 'editor') && <button className="icon-button runner-delete" aria-label={`Delete runner ${runner.name}`} title={`Delete ${runner.name}`} onClick={() => { setRunnerToDelete(runner); setDeleteError('') }}><Trash2 size={15} /></button>}</div>)}</div> : <div className="table-empty"><Network size={20} /><strong>No runners connected</strong><span>Register a laptop, server, or institutional compute node.</span><RunnerDialog projectId={projectId} onCreated={refresh} /></div>}<div className="runner-security"><ShieldCheck size={14} /><span>Credentials stay on each runner. Studio only coordinates authorized tasks.</span></div></Card>
    <Dialog open={Boolean(runnerToDelete)} onOpenChange={(open) => { if (!open && !deleting) setRunnerToDelete(null) }}><DialogContent><DialogHeader><DialogTitle>Delete {runnerToDelete?.name}?</DialogTitle><DialogDescription>This revokes the runner token immediately. Existing jobs and sessions remain in project history, but work on this runner can no longer progress.</DialogDescription></DialogHeader>{deleteError && <p className="form-error" role="alert">{deleteError}</p>}<DialogFooter><Button variant="outline" disabled={deleting} onClick={() => setRunnerToDelete(null)}>Cancel</Button><Button variant="destructive" disabled={deleting} onClick={() => void deleteRunner()}><Trash2 size={14} />{deleting ? 'Deleting…' : 'Delete runner'}</Button></DialogFooter></DialogContent></Dialog>
  </>
}

export default App
