import type { FormEvent, ReactNode } from 'react'
import { Bot, Check, CircleStop, ChevronDown, Copy, Download, ExternalLink, FileJson, FileText, FolderOpen, FolderTree, FlaskConical, Image, Package, Pencil, Search, Table2, TerminalSquare, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Group, Panel, Separator as ResizeHandle } from 'react-resizable-panels'
import SessionStatus from '@/components/SessionStatus'
import { agentName } from '@/lib/agent-name'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { FileTree, type FileTreeNode } from '@/components/assistant-ui/elements/file-tree'
import { CodeDiff, type DiffLine } from '@/components/assistant-ui/elements/code-diff'
import { SyntaxHighlighter } from '@/components/assistant-ui/elements/shiki-highlighter'
import type { Session, SessionArtifact } from '@/types/studio'
import MarkdownContent from '@/components/MarkdownContent'
import SessionInspectorContext from './SessionInspectorContext'
import './ChatSessionPage.css'

type InspectorTab = 'files' | 'artifacts' | 'experiments' | 'terminal' | 'agents'
const inspectorSections = [
  ['files', 'Files', FolderTree],
  ['artifacts', 'Artifacts', Package],
  ['experiments', 'Experiments', FlaskConical],
  ['terminal', 'Terminal', TerminalSquare],
] as const

function WorktreeArtifacts({ projectId, sessionId, worktree, tab }: { projectId: string; sessionId: string; worktree: string; tab: Exclude<InspectorTab, 'agents'> }) {
  const [artifacts, setArtifacts] = useState<SessionArtifact[]>([])
  const [files, setFiles] = useState<{ name: string; path: string; is_dir: boolean }[]>([])
  const [directory, setDirectory] = useState('.')
  const [fileQuery, setFileQuery] = useState('')
  const [artifactQuery, setArtifactQuery] = useState('')
  const [filePreviews, setFilePreviews] = useState<{ path: string; content: string | null }[]>([])
  const [activeFilePath, setActiveFilePath] = useState('')
  const [showingFile, setShowingFile] = useState(false)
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
  const [fileActionError, setFileActionError] = useState('')
  const [loading, setLoading] = useState(false)
  const base = `/api/v1/projects/${projectId}/sessions/${sessionId}`

  useEffect(() => {
    if (tab !== 'files' && tab !== 'artifacts') return
    let active = true
    async function load() {
      try {
        const response = await fetch(`${base}/${tab === 'files' ? 'diff' : 'artifacts'}`, { credentials: 'include' })
        if (!response.ok) throw new Error(`Could not load ${tab === 'files' ? 'changes' : 'worktree artifacts'} (${response.status})`)
        if (tab === 'files') {
          const items = await response.json() as { path: string }[]
          if (active) setChangedFiles(items)
        } else {
          const items = await response.json() as SessionArtifact[]
          if (active) { setArtifacts(items); setError('') }
        }
      } catch (problem) {
        if (active) setError(problem instanceof Error ? problem.message : 'Could not load worktree artifacts')
      }
    }
    void load()
    const interval = window.setInterval(() => void load(), 10000)
    return () => { active = false; window.clearInterval(interval) }
  }, [base, tab])

  useEffect(() => {
    if (tab !== 'files') return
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
    const interval = window.setInterval(() => void loadTree(), 10000)
    return () => { active = false; window.clearInterval(interval) }
  }, [base, directory, tab])

  useEffect(() => {
    if (tab !== 'files' || !showingFile || !activeFilePath) return
    let active = true
    async function refreshPreview() {
      try {
        const response = await fetch(`${base}/file?path=${encodeURIComponent(activeFilePath)}`, { credentials: 'include' })
        if (!response.ok) return
        const content = await response.text()
        if (active) setFilePreviews((current) => current.map((item) => item.path === activeFilePath && item.content !== content ? { ...item, content } : item))
      } catch { /* Keep the last successful preview until the next refresh. */ }
    }
    const interval = window.setInterval(() => void refreshPreview(), 10000)
    return () => { active = false; window.clearInterval(interval) }
  }, [activeFilePath, base, showingFile, tab])

  async function openFile(path: string) {
    setSelectedDiffPath('')
    setDiff(null)
    setActiveFilePath(path)
    setShowingFile(true)
    if (filePreviews.some((item) => item.path === path)) return
    setSelected(null)
    setFilePreviews((current) => [...current, { path, content: null }])
    try {
      const response = await fetch(`${base}/file?path=${encodeURIComponent(path)}`, { credentials: 'include' })
      if (!response.ok) throw new Error(`Could not preview file (${response.status})`)
      const content = await response.text()
      setFilePreviews((current) => current.map((item) => item.path === path ? { ...item, content } : item))
    } catch (problem) {
      const content = problem instanceof Error ? problem.message : 'Could not preview file'
      setFilePreviews((current) => current.map((item) => item.path === path ? { ...item, content } : item))
    }
  }

  function closeFileTab(path: string) {
    const index = filePreviews.findIndex((item) => item.path === path)
    const remaining = filePreviews.filter((item) => item.path !== path)
    setFilePreviews(remaining)
    if (activeFilePath === path) {
      setActiveFilePath(remaining[Math.max(0, index - 1)]?.path ?? '')
      setShowingFile(remaining.length > 0)
    }
  }

  async function runDesktopAction(action: 'open-in-editor' | 'reveal-in-files', path: string) {
    setFileActionError('')
    try {
      const response = await fetch(`${base}/${action}?path=${encodeURIComponent(path)}`, {
        method: 'POST',
        credentials: 'include',
      })
      if (!response.ok) {
        const detail = await response.json().catch(() => null) as { detail?: string } | null
        throw new Error(detail?.detail ?? `Could not ${action === 'open-in-editor' ? 'open the editor' : 'reveal the file'} (${response.status})`)
      }
    } catch (problem) {
      setFileActionError(problem instanceof Error ? problem.message : 'Could not open the desktop app')
    }
  }

  async function openDiff(path: string) {
    setSelected(null)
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
  const visibleFiles = files.filter((file) => `${file.name} ${file.path}`.toLowerCase().includes(fileQuery.trim().toLowerCase()))
  const visibleArtifacts = artifacts.filter((item) => `${item.name} ${item.path} ${item.kind}`.toLowerCase().includes(artifactQuery.trim().toLowerCase()))
  const directoryParts = directory === '.' ? [] : directory.split('/')
  const activeFile = filePreviews.find((item) => item.path === activeFilePath)
  const fileLanguage = (path: string) => ({ py: 'python', pyw: 'python', js: 'javascript', jsx: 'jsx', ts: 'typescript', tsx: 'tsx', json: 'json', toml: 'toml', yml: 'yaml', yaml: 'yaml', md: 'markdown', sh: 'bash', html: 'html', css: 'css', sql: 'sql' } as Record<string, string>)[path.split('.').at(-1)?.toLowerCase() ?? ''] ?? 'text'
  const worktreeName = worktree.split('/').at(-1) || worktree
  const readableWorktreeName = /^[0-9a-f]{8}-[0-9a-f-]{27,}$/i.test(worktreeName) ? 'Session worktree' : worktreeName
  return <aside className="worktree-panel" aria-label="Worktree files and artifacts">
    <header><div><p className="eyebrow">THIS WORKTREE</p><strong title={worktree}>{readableWorktreeName}</strong></div><span title={worktree}>{worktree}</span></header>
    {tab === 'files' && <>
      {!showingFile && <div className="worktree-file-browser">
        <nav className="worktree-breadcrumbs" aria-label="File path">
          <button type="button" aria-current={directory === '.' ? 'location' : undefined} onClick={() => { setDirectory('.'); setSelected(null); setSelectedDiffPath('') }}>Workspace</button>
          {directoryParts.map((part, index) => <span key={`${part}-${index}`}>
            <ChevronDown size={12} aria-hidden="true" />
            <button type="button" aria-current={index === directoryParts.length - 1 ? 'location' : undefined} onClick={() => { setDirectory(directoryParts.slice(0, index + 1).join('/')); setSelected(null); setSelectedDiffPath('') }}>{part}</button>
          </span>)}
        </nav>
        <label className="worktree-search"><Search size={14} aria-hidden="true" /><Input type="search" aria-label="Search files" placeholder="Search this folder" value={fileQuery} onChange={(event) => setFileQuery(event.target.value)} /></label>
        <FileTree
          label={directory === '.' ? 'Files' : directory}
          nodes={visibleFiles.map((file): FileTreeNode => ({ path: file.path, name: file.name, depth: 0, kind: file.is_dir ? 'folder' : 'file' }))}
          visibleCount={visibleFiles.length}
          totalAdditions={0}
          totalDeletions={0}
          showChanges={false}
          selectedPath={activeFilePath}
          onNodeSelect={(node) => node.kind === 'folder' ? (setDirectory(node.path), setSelected(null), setSelectedDiffPath('')) : void openFile(node.path)}
        />
        {!files.length && <small className="worktree-artifact-empty">{treeError || 'This folder is empty.'}</small>}
        {!!files.length && !visibleFiles.length && <small className="worktree-artifact-empty">No files match “{fileQuery}”.</small>}
      </div>}
      {filePreviews.length > 0 && <div className="worktree-file-tabs" role="tablist" aria-label="Open files">
        {filePreviews.map((file) => <div className="worktree-file-tab" key={file.path} role="group" aria-label={`Open file ${file.path}`}>
          <button type="button" role="tab" aria-selected={activeFilePath === file.path} title={file.path} onClick={() => { setActiveFilePath(file.path); setShowingFile(true) }}><FileText size={13} /><span>{file.path.split('/').at(-1)}</span></button>
          <button type="button" className="worktree-file-tab-close" aria-label={`Close ${file.path}`} title={`Close ${file.path}`} onClick={() => closeFileTab(file.path)}><X size={12} /></button>
        </div>)}
      </div>}
      {activeFile && <section className="worktree-file-preview" aria-label={`Preview ${activeFile.path}`}>
        <header><strong title={activeFile.path}>{activeFile.path}</strong><span>
          <button type="button" className="worktree-download" aria-label="Copy file path" title="Copy path" onClick={() => { void navigator.clipboard?.writeText(activeFile.path) }}><Copy size={14} /></button>
          <button type="button" className="worktree-download" aria-label="Open in default text editor" title="Open in default text editor" onClick={() => void runDesktopAction('open-in-editor', activeFile.path)}><ExternalLink size={14} /></button>
          <button type="button" className="worktree-download" aria-label="Reveal in file manager" title="Reveal in file manager" onClick={() => void runDesktopAction('reveal-in-files', activeFile.path)}><FolderOpen size={14} /></button>
        </span></header>
        {fileActionError && <p className="form-error" role="alert">{fileActionError}</p>}
        {activeFile.content === null ? <p className="muted-copy">Loading file…</p> : <SyntaxHighlighter code={activeFile.content} language={fileLanguage(activeFile.path)} className="worktree-code-editor" />}
      </section>}
      {!showingFile && <>
      <div className="worktree-artifact-heading">Changes <span>{changedFiles.length}</span></div>
      {changedFiles.length ? <div className="worktree-artifact-list worktree-changes-list">{changedFiles.map(({ path }) => <button key={path} className="worktree-artifact" type="button" aria-pressed={selectedDiffPath === path} title={`View changes in ${path}`} onClick={() => void openDiff(path)}><FileText size={15} /><span><strong>{path.split('/').at(-1)}</strong><small>{path}</small></span></button>)}</div> : <p className="worktree-artifact-empty">No changes in this worktree yet.</p>}
      {selectedDiffPath && <section className="worktree-preview" aria-label={`Changes in ${selectedDiffPath}`}>
        {diffLoading ? <p className="muted-copy">Loading diff…</p> : diffError ? <p className="form-error" role="alert">{diffError}</p> : diff?.binary ? <p className="muted-copy">Binary file changes are not shown.</p> : diff && <CodeDiff filename={diff.path} additions={diff.additions} deletions={diff.deletions} lines={diff.lines} cycle={0} className="max-w-none" />}
      </section>}
      </>}
    </>}
    {tab === 'artifacts' && <>
      <div className="worktree-artifact-heading">Run outputs <span>{visibleArtifacts.length} / {artifacts.length}</span></div>
      <label className="worktree-search"><Search size={14} aria-hidden="true" /><Input type="search" aria-label="Search artifacts" placeholder="Search outputs" value={artifactQuery} onChange={(event) => setArtifactQuery(event.target.value)} /></label>
      {visibleArtifacts.length ? <div className="worktree-artifact-list">{visibleArtifacts.map((item) => {
      const Icon = item.kind === 'image' ? Image : item.kind === 'table' ? Table2 : item.kind === 'data' ? FileJson : FileText
      return <button key={item.path} className="worktree-artifact" type="button" aria-pressed={selected?.path === item.path} title={item.path} onClick={() => void openArtifact(item)}><Icon size={15} /><span><strong>{item.name}</strong><small>{item.path}</small></span></button>
      })}</div> : <p className="worktree-artifact-empty">{error || (artifacts.length ? 'No outputs match your search.' : 'Generated charts and data files will appear here.')}</p>}
      {selected && <section className="worktree-preview" aria-label={`Preview ${selected.name}`}>
      <header><strong title={selected.path}>{selected.name}</strong><span><a className="worktree-download" href={downloadUrl ?? undefined} download={selected.name} aria-label={`Download ${selected.name}`} title="Download artifact"><Download size={14} /></a><Button variant="ghost" size="icon" aria-label="Close artifact preview" onClick={() => { setSelected(null); setPreview(null) }}><X size={14} /></Button></span></header>
      <div className="worktree-preview-meta"><code>{selected.path}</code><span>{selected.kind}</span><span>{selected.size < 1024 ? `${selected.size} B` : `${(selected.size / 1024).toFixed(1)} KB`}</span></div>
      {error ? <p className="form-error" role="alert">{error}</p> : loading ? <p className="muted-copy">Loading preview…</p> : selected.kind === 'image' && artifactUrl ? <img src={artifactUrl} alt={selected.name} /> : selected.kind === 'table' && Array.isArray(preview) ? <><div className="worktree-table-wrap"><table><tbody>{preview.map((row, rowIndex) => <tr key={rowIndex}>{row.map((cell, cellIndex) => rowIndex === 0 ? <th key={cellIndex}>{cell}</th> : <td key={cellIndex}>{cell}</td>)}</tr>)}</tbody></table></div>{previewTruncated && <small className="muted-copy">Showing the first 100 rows.</small>}</> : selected.kind === 'document' && typeof preview === 'string' ? <div className="worktree-markdown"><MarkdownContent>{preview}</MarkdownContent></div> : typeof preview === 'string' ? <pre>{preview}</pre> : null}
      </section>}
    </>}
    {tab === 'experiments' && <p className="worktree-artifact-empty">Experiment runs will appear here when available for this session.</p>}
    {tab === 'terminal' && <p className="worktree-artifact-empty">Terminal access is not available for this worktree yet.</p>}
  </aside>
}

export default function ChatSessionPage({ title, description, status, runner, worktree, primarySession, delegatedAgents = [], selectedAgent, selectedAgentRunner, selectedAgentWorktree, selectedAgentContent, onCloseAgent, onOpenAgent, onStopAgent, onRetry, onRename, children }: {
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
  onOpenAgent?: (session: Session) => void
  onStopAgent?: (session: Session) => Promise<void>
  onRetry?: () => Promise<void>
  onRename?: (title: string) => Promise<void>
  children: ReactNode
}) {
  const [actionError, setActionError] = useState('')
  const [inspectorOpen, setInspectorOpen] = useState(Boolean(selectedAgent))
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>(selectedAgent ? 'agents' : 'files')
  const [inspectorTabs, setInspectorTabs] = useState<InspectorTab[]>(selectedAgent ? ['agents'] : [])
  const [inspectorWidth, setInspectorWidth] = useState(36)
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
  function openInspectorTab(tab: InspectorTab) {
    setInspectorTabs((current) => current.includes(tab) ? current : [...current, tab])
    setInspectorTab(tab)
    setInspectorOpen(true)
  }
  function closeInspectorTab(tab: InspectorTab) {
    const index = inspectorTabs.indexOf(tab)
    const remaining = inspectorTabs.filter((item) => item !== tab)
    setInspectorTabs(remaining)
    if (inspectorTab === tab) {
      const nextTab = remaining[Math.max(0, index - 1)]
      if (nextTab) setInspectorTab(nextTab)
      else setInspectorOpen(false)
    }
  }

  return <section className="chat-session-page" aria-description={description || undefined}>
    <header className="session-toolbar">
      <div className="session-toolbar-title">
        {editingTitle ? <form className="session-title-form" onSubmit={(event) => void saveTitle(event)}>
          <Input autoFocus maxLength={200} aria-label="Session name" value={titleDraft} onChange={(event) => setTitleDraft(event.target.value)} onKeyDown={(event) => { if (event.key === 'Escape') { setTitleDraft(title); setEditingTitle(false) } }} />
          <Button variant="ghost" size="icon" aria-label="Save session name" title="Save" disabled={!titleDraft.trim() || savingTitle} type="submit"><Check size={15} /></Button>
          <Button variant="ghost" size="icon" aria-label="Cancel rename" title="Cancel" disabled={savingTitle} type="button" onClick={() => { setTitleDraft(title); setEditingTitle(false) }}><X size={15} /></Button>
        </form> : <div className="session-toolbar-name"><h1 title={title}>{title}</h1>{onRename && <Button variant="ghost" size="icon" aria-label="Rename session" title="Rename session" onClick={() => { setTitleDraft(title); setEditingTitle(true) }}><Pencil size={14} /></Button>}</div>}
      </div>
      <div className="session-toolbar-actions">
        <nav className="session-workspace-actions" aria-label="Open workspace tools">
          {inspectorSections.map(([tab, label, Icon]) => <Button key={tab} variant="ghost" size="icon" aria-label={`Open ${label} tab`} title={label} aria-pressed={inspectorOpen && inspectorTab === tab} onClick={() => openInspectorTab(tab)}>
            <Icon size={16} />
          </Button>)}
        </nav>
        {status === 'interrupted' && onRetry && <Button variant="outline" size="sm" onClick={() => void onRetry()}>Retry</Button>}
      </div>
    </header>
    {actionError && <p className="form-error chat-action-error" role="alert">{actionError}</p>}
    <div className="chat-workspace">
      <Group
        className="chat-panel-group"
        orientation="horizontal"
        defaultLayout={inspectorOpen ? { conversation: 100 - inspectorWidth, inspector: inspectorWidth } : { conversation: 100 }}
        onLayoutChange={(layout) => { if (layout.inspector) setInspectorWidth(layout.inspector) }}
      >
        <Panel id="conversation" minSize={inspectorOpen ? '35%' : '100%'} className="chat-primary-thread">
          <SessionInspectorContext.Provider value={nativeInspectorTarget}>{children}</SessionInspectorContext.Provider>
        </Panel>
        {inspectorOpen && <ResizeHandle className="workspace-resize-handle" aria-label="Resize workspace panel" />}
        {inspectorOpen && <Panel id="inspector" minSize="22%" maxSize="65%" className="chat-inspector-panel">
            <aside className="workspace-inspector" aria-label="Workspace panel">
              <header className="workspace-inspector-header">
                <nav className="workspace-open-tabs" role="tablist" aria-label="Open workspace tabs">
                  {inspectorTabs.map((tab) => {
                    const section = inspectorSections.find(([id]) => id === tab)
                    const label = section?.[1] ?? 'Agents'
                    const Icon = section?.[2] ?? Bot
                    return <div className="workspace-open-tab" key={tab} role="group" aria-label={`${label} tab`}>
                      <button type="button" role="tab" aria-selected={inspectorTab === tab} onClick={() => setInspectorTab(tab)}><Icon size={14} /><span>{label}</span></button>
                      <button type="button" className="workspace-tab-close" aria-label={`Close ${label} tab`} title={`Close ${label} tab`} onClick={() => closeInspectorTab(tab)}><X size={12} /></button>
                    </div>
                  })}
                </nav>
                <Button variant="ghost" size="icon" aria-label="Close workspace panel" title="Close panel" onClick={() => setInspectorOpen(false)}><X size={15} /></Button>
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
                <button className="delegated-agent-open" onClick={() => { openInspectorTab('agents'); onOpenAgent?.(agent) }} aria-label={`Open ${objective}`}>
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
        </div>
            </aside>
          </Panel>}
      </Group>
    </div>
  </section>
}
