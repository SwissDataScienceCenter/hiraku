import type { FormEvent, ReactNode } from 'react'
import { Check, CircleStop, ChevronDown, Download, Ellipsis, FileJson, FileText, FolderTree, FlaskConical, Image, Package, PanelRight, PanelRightClose, Pencil, Table2, TerminalSquare, Bot, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import SessionStatus from '@/components/SessionStatus'
import { agentName } from '@/lib/agent-name'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { FileTree, type FileTreeNode } from '../../@/components/assistant-ui/elements/file-tree'
import { CodeDiff, type DiffLine } from '../../@/components/assistant-ui/elements/code-diff'
import type { Session, SessionArtifact } from '@/types/studio'
import MarkdownContent from '@/components/MarkdownContent'
import SessionInspectorContext from './SessionInspectorContext'
import './ChatSessionPage.css'

type InspectorTab = 'files' | 'artifacts' | 'experiments' | 'terminal' | 'agents'

function WorktreeArtifacts({ projectId, sessionId, worktree, tab }: { projectId: string; sessionId: string; worktree: string; tab: Exclude<InspectorTab, 'agents'> }) {
  const [artifacts, setArtifacts] = useState<SessionArtifact[]>([])
  const [files, setFiles] = useState<{ name: string; path: string; is_dir: boolean }[]>([])
  const [directory, setDirectory] = useState('.')
  const [filePreview, setFilePreview] = useState<{ path: string; content: string | null } | null>(null)
  const [changedFiles, setChangedFiles] = useState<{ path: string }[]>([])
  const [selectedDiffPath, setSelectedDiffPath] = useState('')
  const [diff, setDiff] = useState<{ path: string; additions: number; deletions: number; lines: DiffLine[]; binary?: boolean } | null>(null)
  const [diffLoading, setDiffLoading] = useState(false)
  const [diffError, setDiffError] = useState('')
  const [treeError, setTreeError] = useState('')
  const [selected, setSelected] = useState<SessionArtifact | null>(null)
  const [preview, setPreview] = useState<string | string[][] | null>(null)
  const [previewTruncated, setPreviewTruncated] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const base = `/api/v1/projects/${projectId}/sessions/${sessionId}`

  useEffect(() => {
    let active = true
    async function load() {
      try {
        const response = await fetch(`${base}/artifacts`, { credentials: 'include' })
        if (!response.ok) throw new Error(`Could not load worktree artifacts (${response.status})`)
        const items = await response.json() as SessionArtifact[]
        if (active) {
          setArtifacts(items)
          setError('')
        }
        const changes = await fetch(`${base}/diff`, { credentials: 'include' })
        if (!changes.ok) throw new Error(`Could not load changes (${changes.status})`)
        if (active) setChangedFiles(await changes.json() as { path: string }[])
      } catch (problem) {
        if (active) setError(problem instanceof Error ? problem.message : 'Could not load worktree artifacts')
      }
    }
    void load()
    const interval = window.setInterval(() => void load(), 5000)
    return () => { active = false; window.clearInterval(interval) }
  }, [base])

  useEffect(() => {
    let active = true
    async function loadTree() {
      try {
        const response = await fetch(`${base}/tree?path=${encodeURIComponent(directory)}`, { credentials: 'include' })
        if (!response.ok) throw new Error(`Could not load files (${response.status})`)
        const items = await response.json() as typeof files
        if (active) { setFiles(items); setTreeError('') }
      } catch (problem) {
        if (active) setTreeError(problem instanceof Error ? problem.message : 'Could not load files')
      }
    }
    void loadTree()
    const interval = window.setInterval(() => void loadTree(), 5000)
    return () => { active = false; window.clearInterval(interval) }
  }, [base, directory])

  async function openFile(path: string) {
    setSelectedDiffPath('')
    setDiff(null)
    const artifact = artifacts.find((item) => item.path === path)
    if (artifact) { await openArtifact(artifact); return }
    setSelected(null)
    setFilePreview({ path, content: null })
    try {
      const response = await fetch(`${base}/file?path=${encodeURIComponent(path)}`, { credentials: 'include' })
      if (!response.ok) throw new Error(`Could not preview file (${response.status})`)
      setFilePreview({ path, content: await response.text() })
    } catch (problem) {
      setFilePreview({
        path,
        content: problem instanceof Error ? problem.message : 'Could not preview file',
      })
    }
  }

  async function openDiff(path: string) {
    setSelected(null)
    setFilePreview(null)
    setSelectedDiffPath(path)
    setDiff(null)
    setDiffError('')
    setDiffLoading(true)
    try {
      const response = await fetch(`${base}/diff?path=${encodeURIComponent(path)}`, { credentials: 'include' })
      if (!response.ok) throw new Error(`Could not load diff (${response.status})`)
      setDiff(await response.json() as { path: string; additions: number; deletions: number; lines: DiffLine[]; binary?: boolean })
    } catch (problem) {
      setDiffError(problem instanceof Error ? problem.message : 'Could not load diff')
    } finally {
      setDiffLoading(false)
    }
  }

  async function openArtifact(item: SessionArtifact) {
    setSelectedDiffPath('')
    setDiff(null)
    setSelected(item)
    setPreview(null)
    setPreviewTruncated(false)
    setError('')
    if (item.kind === 'image') return
    setLoading(true)
    try {
      const response = await fetch(`${base}/artifact?path=${encodeURIComponent(item.path)}`, { credentials: 'include' })
      if (!response.ok) throw new Error(`Could not preview ${item.name} (${response.status})`)
      if (item.kind === 'table') {
        const data = await response.json() as { rows: string[][]; truncated: boolean }
        setPreview(data.rows)
        setPreviewTruncated(data.truncated)
      } else setPreview(await response.text())
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : `Could not preview ${item.name}`)
    } finally {
      setLoading(false)
    }
  }

  const artifactUrl = selected && `${base}/artifact?path=${encodeURIComponent(selected.path)}`
  const downloadUrl = selected && `${artifactUrl}&download=true`
  return <aside className="worktree-panel" aria-label="Worktree files and artifacts">
    <header><div><p className="eyebrow">THIS WORKTREE</p><strong title={worktree}>{worktree.split('/').at(-1) || worktree}</strong></div><span title={worktree}>{worktree}</span></header>
    {tab === 'files' && <>
      <div className="worktree-file-browser">
        {directory !== '.' && <Button variant="ghost" size="sm" onClick={() => { setDirectory(directory.split('/').slice(0, -1).join('/') || '.'); setFilePreview(null); setSelected(null); setSelectedDiffPath('') }}>← Parent folder</Button>}
        <FileTree
          label={directory === '.' ? 'Files' : directory}
          nodes={files.map((file): FileTreeNode => ({ path: file.path, name: file.name, depth: 0, kind: file.is_dir ? 'folder' : 'file' }))}
          visibleCount={files.length}
          totalAdditions={0}
          totalDeletions={0}
          showChanges={false}
          onNodeSelect={(node) => node.kind === 'folder' ? (setDirectory(node.path), setFilePreview(null), setSelected(null), setSelectedDiffPath('')) : void openFile(node.path)}
        />
        {!files.length && <small className="worktree-artifact-empty">{treeError || 'This folder is empty.'}</small>}
      </div>
      {filePreview && <section className="worktree-file-preview"><strong>{filePreview.path}</strong><pre>{filePreview.content ?? 'Loading…'}</pre></section>}
      <div className="worktree-artifact-heading">Changes <span>{changedFiles.length}</span></div>
      {changedFiles.length ? <div className="worktree-artifact-list">{changedFiles.map(({ path }) => <button key={path} className="worktree-artifact" type="button" aria-pressed={selectedDiffPath === path} title={`View changes in ${path}`} onClick={() => void openDiff(path)}><FileText size={15} /><span><strong>{path.split('/').at(-1)}</strong><small>{path}</small></span></button>)}</div> : <p className="worktree-artifact-empty">No changes in this worktree yet.</p>}
      {selectedDiffPath && <section className="worktree-preview" aria-label={`Changes in ${selectedDiffPath}`}>
        {diffLoading ? <p className="muted-copy">Loading diff…</p> : diffError ? <p className="form-error" role="alert">{diffError}</p> : diff?.binary ? <p className="muted-copy">Binary file changes are not shown.</p> : diff && <CodeDiff filename={diff.path} additions={diff.additions} deletions={diff.deletions} lines={diff.lines} cycle={0} className="max-w-none" />}
      </section>}
    </>}
    {tab === 'artifacts' && <>
      <div className="worktree-artifact-heading">Run outputs <span>{artifacts.length}</span></div>
      {artifacts.length ? <div className="worktree-artifact-list">{artifacts.map((item) => {
      const Icon = item.kind === 'image' ? Image : item.kind === 'table' ? Table2 : item.kind === 'data' ? FileJson : FileText
      return <button key={item.path} className="worktree-artifact" type="button" aria-pressed={selected?.path === item.path} title={item.path} onClick={() => void openArtifact(item)}><Icon size={15} /><span><strong>{item.name}</strong><small>{item.path}</small></span></button>
      })}</div> : <p className="worktree-artifact-empty">{error || 'Generated charts and data files will appear here.'}</p>}
      {selected && <section className="worktree-preview" aria-label={`Preview ${selected.name}`}>
      <header><strong>{selected.name}</strong><span><a className="worktree-download" href={downloadUrl ?? undefined} download={selected.name} aria-label={`Download ${selected.name}`} title="Download artifact"><Download size={14} /></a><Button variant="ghost" size="icon" aria-label="Close artifact preview" onClick={() => { setSelected(null); setPreview(null) }}><X size={14} /></Button></span></header>
      {error ? <p className="form-error" role="alert">{error}</p> : loading ? <p className="muted-copy">Loading preview…</p> : selected.kind === 'image' && artifactUrl ? <img src={artifactUrl} alt={selected.name} /> : selected.kind === 'table' && Array.isArray(preview) ? <><div className="worktree-table-wrap"><table><tbody>{preview.map((row, rowIndex) => <tr key={rowIndex}>{row.map((cell, cellIndex) => rowIndex === 0 ? <th key={cellIndex}>{cell}</th> : <td key={cellIndex}>{cell}</td>)}</tr>)}</tbody></table></div>{previewTruncated && <small className="muted-copy">Showing the first 100 rows.</small>}</> : selected.kind === 'document' && typeof preview === 'string' ? <div className="worktree-markdown"><MarkdownContent>{preview}</MarkdownContent></div> : typeof preview === 'string' ? <pre>{preview}</pre> : null}
      </section>}
    </>}
    {tab === 'experiments' && <p className="worktree-artifact-empty">Experiment runs will appear here when available for this session.</p>}
    {tab === 'terminal' && <p className="worktree-artifact-empty">Terminal access is not available for this worktree yet.</p>}
  </aside>
}

export default function ChatSessionPage({ title, description, status, runner, worktree, primarySession, delegatedAgents = [], selectedAgent, selectedAgentRunner, selectedAgentWorktree, selectedAgentContent, onCloseAgent, onBack, onOpenAgent, onStopAgent, onRetry, onRename, onDelete, children }: {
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
  onRetry?: () => Promise<void>
  onRename?: (title: string) => Promise<void>
  onDelete?: () => ReactNode
  children: ReactNode
}) {
  const [actionError, setActionError] = useState('')
  const [inspectorOpen, setInspectorOpen] = useState(true)
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>(selectedAgent ? 'agents' : 'files')
  const [editingTitle, setEditingTitle] = useState(false)
  const [titleDraft, setTitleDraft] = useState(title)
  const [savingTitle, setSavingTitle] = useState(false)
  const [nativeInspectorTarget, setNativeInspectorTarget] = useState<HTMLElement | null>(null)
  async function stopAgent(session: Session) {
    setActionError('')
    try { await onStopAgent?.(session) }
    catch (error) { setActionError(error instanceof Error ? error.message : 'Could not stop agent') }
  }
  async function saveTitle(event: FormEvent) {
    event.preventDefault()
    const next = titleDraft.trim()
    if (!next || !onRename) return
    setSavingTitle(true)
    setActionError('')
    try {
      await onRename(next)
      setTitleDraft(next)
      setEditingTitle(false)
    } catch (error) {
      setActionError(error instanceof Error ? error.message : 'Could not rename session')
    } finally {
      setSavingTitle(false)
    }
  }
  const runningAgents = delegatedAgents.filter((agent) => ['queued', 'starting', 'active'].includes(agent.status)).length
  const stoppingAgents = delegatedAgents.filter((agent) => agent.status === 'cancel_requested').length
  const rawBranch = worktree?.split('/').filter(Boolean).at(-1)
  const branch = rawBranch && !/^[0-9a-f]{8}-[0-9a-f-]{27,}$/i.test(rawBranch) ? rawBranch : 'Session worktree'
  const runtime = agentName(primarySession.agent)

  return <section className="chat-session-page">
    <header className="session-toolbar">
      <div className="session-toolbar-title">
        {editingTitle ? <form className="session-title-form" onSubmit={(event) => void saveTitle(event)}>
          <Input autoFocus maxLength={200} aria-label="Session name" value={titleDraft} onChange={(event) => setTitleDraft(event.target.value)} onKeyDown={(event) => { if (event.key === 'Escape') { setTitleDraft(title); setEditingTitle(false) } }} />
          <Button variant="ghost" size="icon" aria-label="Save session name" title="Save" disabled={!titleDraft.trim() || savingTitle} type="submit"><Check size={15} /></Button>
          <Button variant="ghost" size="icon" aria-label="Cancel rename" title="Cancel" disabled={savingTitle} type="button" onClick={() => { setTitleDraft(title); setEditingTitle(false) }}><X size={15} /></Button>
        </form> : <div className="session-toolbar-name"><h1 title={title}>{title}</h1>{onRename && <Button variant="ghost" size="icon" aria-label="Rename session" title="Rename session" onClick={() => { setTitleDraft(title); setEditingTitle(true) }}><Pencil size={14} /></Button>}</div>}
        <div className="session-toolbar-meta"><span>{runtime}</span><span>{runner}</span><SessionStatus status={status} waitingForInput={primarySession.waiting_for_input} /><span title={worktree ?? 'No worktree'}>{branch}</span></div>
      </div>
      <div className="session-toolbar-actions">
        {['queued', 'starting', 'active'].includes(status) && <Button variant="outline" size="sm" className="terminate-session" onClick={() => void stopAgent(primarySession)}><CircleStop size={14} /> Stop session</Button>}
        {status === 'interrupted' && onRetry && <Button variant="outline" size="sm" onClick={() => void onRetry()}>Retry</Button>}
        {onDelete?.()}
        <Button variant="ghost" size="icon" aria-label={inspectorOpen ? 'Close workspace inspector' : 'Open workspace inspector'} aria-expanded={inspectorOpen} title={inspectorOpen ? 'Hide inspector' : 'Show inspector'} onClick={() => setInspectorOpen((open) => !open)}>{inspectorOpen ? <PanelRightClose size={16} /> : <PanelRight size={16} />}</Button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild><Button variant="ghost" size="icon" aria-label="Session actions" title="Session actions"><Ellipsis size={17} /></Button></DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="session-overflow-menu">
            <DropdownMenuLabel>Session details</DropdownMenuLabel>
            <DropdownMenuItem disabled><span className="session-overflow-label">Worktree</span><code>{branch}</code></DropdownMenuItem>
            <DropdownMenuItem disabled><span className="session-overflow-label">Session ID</span><code>{primarySession.id}</code></DropdownMenuItem>
            <DropdownMenuItem disabled className="session-overflow-objective">{description}</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={onBack}>Project overview</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </header>
    {actionError && <p className="form-error chat-action-error" role="alert">{actionError}</p>}
    <div className={`chat-workspace${inspectorOpen ? ' inspector-open' : ''}`}>
      <SessionInspectorContext.Provider value={nativeInspectorTarget}>
        <div className="chat-primary-thread">{children}</div>
      </SessionInspectorContext.Provider>
      {inspectorOpen && <button className="inspector-scrim" aria-label="Close workspace inspector" onClick={() => setInspectorOpen(false)} />}
      <aside className={`workspace-inspector${inspectorOpen ? ' open' : ''}`} aria-label="Workspace inspector" aria-hidden={!inspectorOpen} hidden={!inspectorOpen}>
        <header className="workspace-inspector-header">
          <strong>Workspace</strong>
          <Button variant="ghost" size="icon" aria-label="Close workspace inspector" onClick={() => setInspectorOpen(false)}><X size={15} /></Button>
        </header>
        <div className="workspace-inspector-layout">
          <div className="workspace-inspector-content" role="tabpanel" aria-label={`${inspectorTab} panel`}>
            {inspectorTab === 'agents' ? <div className="inspector-agent-content">
          {delegatedAgents.length > 0 && <section className="delegated-agents" aria-label="Delegated agent sessions">
            <header><span>{runningAgents} running · {stoppingAgents} stopping · {delegatedAgents.length} total</span></header>
            <div className="delegated-agent-list">{delegatedAgents.map((agent) => {
              const running = ['queued', 'starting', 'active'].includes(agent.status)
              const task = agent.objective?.replace(/\s+/g, ' ').trim() || 'Delegated research task'
              const objective = task.length > 100 ? `${task.slice(0, 97).trimEnd()}…` : task
              return <article className="delegated-agent-row" key={agent.id}>
                <button className="delegated-agent-open" onClick={() => { setInspectorOpen(true); setInspectorTab('agents'); onOpenAgent?.(agent) }} aria-label={`Open ${objective}`}>
                  <span className="delegated-agent-copy"><strong>{objective}</strong><span>{agentName(agent.agent)} · {selectedAgentRunner ?? runner}</span><SessionStatus status={agent.status} waitingForInput={agent.waiting_for_input} /></span>
                  <ChevronDown size={14} aria-hidden="true" />
                </button>
                {running && <Button className="delegated-agent-stop" variant="ghost" size="icon" aria-label={`Stop ${objective}`} title="Stop subagent" onClick={() => void stopAgent(agent)}><CircleStop size={15} /></Button>}
              </article>
            })}</div>
          </section>}
          {selectedAgent ? <section className="inspector-selected-agent" aria-label="Selected agent session">
            <header><h2>{selectedAgent.objective?.split('\n', 1)[0] || 'Delegated agent'}</h2><Button variant="ghost" size="icon" aria-label="Close selected agent" onClick={onCloseAgent}><X size={14} /></Button></header>
            <div className="agent-side-meta"><SessionStatus status={selectedAgent.status} waitingForInput={selectedAgent.waiting_for_input} /><span>{selectedAgentRunner ?? 'Runner unavailable'}</span>{selectedAgentWorktree && <code title={selectedAgentWorktree}>{selectedAgentWorktree.split('/').filter(Boolean).at(-1)}</code>}</div>
            <details className="agent-task-details"><summary>Full task instructions</summary><p>{selectedAgent.objective}</p></details>
            {selectedAgentContent}
          </section> : delegatedAgents.length === 0 && <p className="inspector-empty">Delegated agent sessions will appear here.</p>}
          <div className="native-inspector-target" ref={setNativeInspectorTarget} />
            </div> : worktree ? <WorktreeArtifacts key={primarySession.id} projectId={primarySession.project_id} sessionId={primarySession.id} worktree={worktree} tab={inspectorTab} /> : <p className="inspector-empty">This session has no worktree.</p>}
          </div>
          <nav className="workspace-inspector-nav" aria-label="Workspace sections">
            {([
              ['files', 'Files', FolderTree],
              ['artifacts', 'Artifacts', Package],
              ['experiments', 'Experiments', FlaskConical],
              ['terminal', 'Terminal', TerminalSquare],
              ['agents', 'Agents', Bot],
            ] as const).map(([tab, label, Icon]) => <button key={tab} type="button" aria-current={inspectorTab === tab ? 'page' : undefined} onClick={() => setInspectorTab(tab)}>
              <Icon size={17} aria-hidden="true" /><span>{label}</span>{tab === 'agents' && delegatedAgents.length > 0 && <small>{delegatedAgents.length}</small>}
            </button>)}
          </nav>
        </div>
      </aside>
    </div>
  </section>
}
