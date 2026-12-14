import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { Activity, ArrowLeft, Clock3, ExternalLink, Network, Workflow } from 'lucide-react'
import { Background, Controls, ReactFlow, type Edge, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import PageHeading from '@/components/PageHeading'
import { Button } from '@/components/ui/button'
import WorkflowEditor from './WorkflowEditor'
import type { WorkflowExecution, WorkflowTask } from '@/types/studio'
import { useWorkflowDefinitionsQuery, useWorkflowsQuery, workflowKeys } from '@/features/workflows/queries'

type WorkflowDetail = WorkflowExecution & {
  graph: { nodes: { id: string; name: string; metadata: Record<string, unknown> }[]; edges: { source: string; target: string; conditional: boolean; label: unknown }[] }
  inputs: unknown
  outputs: unknown
  error?: string | null
  tasks: WorkflowTask[]
  event_cursor: number
}
type ActivityEvent = { id: number; kind: string; payload: Record<string, unknown>; created_at?: string }

function useWorkflowEvents(
  projectId: string,
  workflowId: string,
  after: number | undefined,
  onEvent: (event: ActivityEvent) => void,
) {
  const callback = useRef(onEvent)
  useEffect(() => { callback.current = onEvent }, [onEvent])
  useEffect(() => {
    if (after == null) return
    const source = new EventSource(
      `/api/v1/projects/${projectId}/events/stream?after=${after}`,
      { withCredentials: true },
    )
    source.onmessage = (message) => {
      const id = Number(message.lastEventId)
      if (!id) return
      const event = { id, ...JSON.parse(message.data) } as ActivityEvent
      if (event.payload.workflow_id === workflowId) callback.current(event)
    }
    return () => source.close()
  }, [after, projectId, workflowId])
}

function duration(startedAt: string, completedAt?: string | null) {
  const seconds = Math.max(0, Math.floor(((completedAt ? Date.parse(completedAt) : Date.now()) - Date.parse(startedAt)) / 1000))
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`
}

function useElapsedRefresh(active: boolean) {
  const [, refresh] = useState(0)
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => refresh(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [active])
}

function useRefreshInterval(active: boolean, refresh: () => void) {
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(refresh, 15_000)
    return () => window.clearInterval(timer)
  }, [active, refresh])
}

export default function WorkflowsPage({ projectId, workflowId, onOpenSession }: {
  projectId: string
  workflowId?: string
  onOpenSession: (sessionId: string) => void
}) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [authoring, setAuthoring] = useState<string | null | undefined>(undefined)
  const [localError, setLocalError] = useState('')
  const activeList = !workflowId && authoring === undefined
  const workflowsQuery = useWorkflowsQuery(projectId, activeList)
  const definitionsQuery = useWorkflowDefinitionsQuery(projectId, activeList)
  const executions = workflowsQuery.data?.items ?? []
  const definitions = definitionsQuery.data ?? []
  const eventCursor = workflowsQuery.data?.event_cursor
  const error = localError || (workflowsQuery.error instanceof Error ? workflowsQuery.error.message : '') || (definitionsQuery.error instanceof Error ? definitionsQuery.error.message : '')
  const load = useCallback(async () => {
    setLocalError('')
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: workflowKeys.executions(projectId) }),
      queryClient.invalidateQueries({ queryKey: workflowKeys.definitions(projectId) }),
    ])
  }, [projectId, queryClient])
  useEffect(() => {
    if (eventCursor == null || workflowId) return
    const source = new EventSource(
      `/api/v1/projects/${projectId}/events/stream?after=${eventCursor}`,
      { withCredentials: true },
    )
    source.onmessage = (message) => {
      const event = JSON.parse(message.data) as ActivityEvent
      if (event.kind === 'workflow.started' || event.kind === 'workflow.task.associated' || event.kind === 'workflow.completed' || event.kind === 'workflow.failed' || event.kind === 'workflow.interrupted') {
        void queryClient.invalidateQueries({ queryKey: workflowKeys.executions(projectId) })
      }
    }
    return () => source.close()
  }, [eventCursor, projectId, queryClient, workflowId])
  useElapsedRefresh(!workflowId && executions.some((execution) => execution.status === 'running'))
  if (workflowId) return <WorkflowDetailPage projectId={projectId} workflowId={workflowId} onOpenSession={onOpenSession} onBack={() => navigate(`/projects/${projectId}/workflows`)} />
  if (authoring !== undefined) return <WorkflowEditor projectId={projectId} definitionId={authoring ?? undefined} onBack={() => setAuthoring(undefined)} onRun={(id) => navigate(`/projects/${projectId}/workflows/${id}`)} />

  return <>
    <PageHeading title="Workflows" description="Author local workflow definitions and inspect native LangGraph executions." action={<><Button onClick={() => setAuthoring(null)}>New workflow</Button> <Button variant="outline" onClick={() => void load()}><Activity size={15} /> Refresh</Button></>} />
    {error && <div className="inline-error" role="alert">{error}<Button variant="outline" size="sm" onClick={() => void load()}>Retry</Button></div>}
    <section className="workflow-definition-list"><h2>Definitions</h2>{definitions.length ? definitions.map((definition) => <button key={definition.id} onClick={() => setAuthoring(definition.id)}><Workflow size={15} /> <strong>{definition.name}</strong><span>{definition.id}</span>{definition.error && <em>{definition.error}</em>}</button>) : <span>No saved definitions.</span>}</section>
    {executions.length ? <div className="workflow-list">
      {executions.map((execution) => <a className="workflow-list-item" key={execution.id} href={`/projects/${projectId}/workflows/${execution.id}`}>
        <span className="workflow-list-icon"><Workflow size={18} /></span>
        <span className="workflow-list-main"><strong>{execution.name}</strong><span>{execution.objective || 'No objective provided'}</span></span>
        <span className={`workflow-status workflow-${execution.status}`}>{execution.status}</span>
        <span className="workflow-list-time"><Clock3 size={13} /> {duration(execution.started_at, execution.completed_at)}</span>
        <span className="workflow-list-time">{execution.participating_agents?.map((agent) => agent.title).join(', ') || 'No agents yet'}</span>
        <span className="workflow-list-time">{new Date(execution.started_at).toLocaleString()}</span>
      </a>)}
    </div> : <div className="record-empty"><Network size={19} /><strong>No workflow executions yet</strong><span>Run a Python LangGraph through hiraku.studio.workflows.Workflows to see it here.</span></div>}
  </>
}

function WorkflowDetailPage({ projectId, workflowId, onOpenSession, onBack }: {
  projectId: string
  workflowId: string
  onOpenSession: (sessionId: string) => void
  onBack: () => void
}) {
  const queryClient = useQueryClient()
  const base = `/api/v1/projects/${projectId}/workflows/${workflowId}`
  const detailQuery = useQuery({
    queryKey: workflowKeys.execution(projectId, workflowId),
    queryFn: ({ signal }) => api<WorkflowDetail>(base, { signal }),
    refetchInterval: (query) => query.state.data?.status === 'running' ? 15_000 : false,
  })
  const detail = detailQuery.data ?? null
  const [events, setEvents] = useState<ActivityEvent[]>([])
  const [selectedTaskId, setSelectedTaskId] = useState<number | null>(null)
  const [eventError, setEventError] = useState('')
  const cursor = useRef(0)
  const error = eventError || (detailQuery.error instanceof Error ? detailQuery.error.message : '')

  const load = useCallback(async () => {
    setEventError('')
    await queryClient.invalidateQueries({ queryKey: workflowKeys.execution(projectId, workflowId) })
  }, [projectId, queryClient, workflowId])

  useEffect(() => { if (detail) cursor.current = Math.max(cursor.current, detail.event_cursor) }, [detail])
  useElapsedRefresh(detail?.status === 'running')
  useRefreshInterval(detail?.status === 'running', load)
  const handleEvent = useCallback((parsed: ActivityEvent) => {
    if (parsed.id <= cursor.current) return
    cursor.current = parsed.id
    setEvents((current) => [...current.slice(-199), parsed])
    if (parsed.kind === 'workflow.task' || parsed.kind === 'workflow.task.associated') {
      const payload = parsed.payload as unknown as WorkflowTask
      queryClient.setQueryData<WorkflowDetail>(workflowKeys.execution(projectId, workflowId), (current) => {
        if (!current) return current
        const index = current.tasks.findIndex((task) => task.task_id === payload.task_id && JSON.stringify(task.namespace) === JSON.stringify(payload.namespace))
        const tasks = [...current.tasks]
        if (index < 0) tasks.push({ ...payload, id: parsed.id } as WorkflowTask)
        else tasks[index] = { ...tasks[index], ...payload }
        return { ...current, tasks }
      })
    }
    if (parsed.kind === 'workflow.completed' || parsed.kind === 'workflow.failed' || parsed.kind === 'workflow.interrupted') void load()
  }, [load, projectId, queryClient, workflowId])
  useWorkflowEvents(projectId, workflowId, detail?.event_cursor, handleEvent)

  const taskByNode = useMemo(() => {
    const map = new Map<string, WorkflowTask[]>()
    for (const task of detail?.tasks ?? []) map.set(task.node_name, [...(map.get(task.node_name) ?? []), task])
    return map
  }, [detail?.tasks])
  const graph = detail?.graph
  const nodes: Node[] = useMemo(() => {
    if (!graph) return []
    const ranks = new Map<string, number>()
    const starts = graph.nodes.filter((node) => node.id === '__start__').map((node) => node.id)
    const queue = starts.length ? starts : graph.nodes.slice(0, 1).map((node) => node.id)
    for (const id of queue) ranks.set(id, 0)
    while (queue.length) {
      const source = queue.shift()!
      for (const edge of graph.edges.filter((item) => item.source === source)) {
        if (!ranks.has(edge.target)) { ranks.set(edge.target, (ranks.get(source) ?? 0) + 1); queue.push(edge.target) }
      }
    }
    const rows = new Map<number, number>()
    return graph.nodes.map((node) => {
      const rank = ranks.get(node.id) ?? 0
      const row = rows.get(rank) ?? 0; rows.set(rank, row + 1)
      const executions = taskByNode.get(node.name) ?? []
      const latest = executions.at(-1)
      return {
        id: node.id,
        position: { x: rank * 230, y: row * 125 },
        data: { label: <div className="workflow-node"><strong>{node.name}</strong><span>{latest?.status ?? 'pending'}{executions.length > 1 ? ` · ${executions.length} runs` : ''}</span></div> },
        className: `workflow-node-${latest?.status ?? 'pending'}`,
        style: { borderRadius: 12, border: '1px solid var(--border-subtle)', color: 'var(--text-primary)', background: 'var(--surface-raised)', minWidth: 150, padding: 10 },
      }
    })
  }, [graph, taskByNode])
  const edges: Edge[] = useMemo(() => (graph?.edges ?? []).map((edge, index) => ({
    id: `${edge.source}-${edge.target}-${index}`,
    source: edge.source,
    target: edge.target,
    label: edge.conditional ? (typeof edge.label === 'string' ? edge.label : 'conditional') : undefined,
    animated: (taskByNode.get(edge.target)?.at(-1)?.status === 'running'),
    style: { stroke: 'var(--text-muted)' },
    labelStyle: { fill: 'var(--text-muted)', fontSize: 11 },
  })), [graph, taskByNode])
  const selectedTask = detail?.tasks.find((task) => task.id === selectedTaskId) ?? detail?.tasks.at(-1)
  const participants = [...new Set((detail?.tasks ?? []).flatMap((task) => task.session_id ? [task.session_id] : []))]

  if (!detail) return <div className="record-empty">{error || 'Loading workflow…'}</div>
  return <>
    <PageHeading eyebrow="WORKFLOW EXECUTION" title={detail.name} description={detail.objective} action={<Button variant="outline" onClick={onBack}><ArrowLeft size={15} /> Workflows</Button>} />
    {error && <div className="inline-error" role="status">{error}</div>}
    {detail.status === 'stale' && <div className="workflow-warning">This execution stopped reporting. Its last persisted state is shown; completion is unknown.</div>}
    <div className="workflow-detail-meta"><span className={`workflow-status workflow-${detail.status}`}>{detail.status}</span><span>Started {new Date(detail.started_at).toLocaleString()}</span><span>Elapsed {duration(detail.started_at, detail.completed_at)}</span><span>{participants.length} participating agents</span></div>
    <div className="workflow-detail-grid">
      <section className="workflow-graph-panel" aria-label="Workflow graph">
        <ReactFlow nodes={nodes} edges={edges} fitView minZoom={0.35} onNodeClick={(_, node) => {
          const graphNode = graph?.nodes.find((item) => item.id === node.id)
          setSelectedTaskId((taskByNode.get(graphNode?.name ?? node.id) ?? []).at(-1)?.id ?? null)
        }}>
          <Background color="var(--border-subtle)" /><Controls />
        </ReactFlow>
      </section>
      <aside className="workflow-inspector">
        <h2>Node inspector</h2>
        {selectedTask ? <>
          <strong>{selectedTask.node_name}</strong><span className={`workflow-status workflow-${selectedTask.status}`}>{selectedTask.status}</span>
          <small>Task {selectedTask.task_id}</small>
          <small>Namespace {selectedTask.namespace.join(' / ') || 'root'}</small>
          {selectedTask.started_at && <small>Started {new Date(selectedTask.started_at).toLocaleString()}</small>}
          {selectedTask.error && <pre className="workflow-json workflow-error">{selectedTask.error}</pre>}
          <h3>Input</h3><pre className="workflow-json">{JSON.stringify(selectedTask.input, null, 2) ?? '—'}</pre>
          <h3>Output</h3><pre className="workflow-json">{JSON.stringify(selectedTask.output, null, 2) ?? '—'}</pre>
          {selectedTask.session_id && <Button variant="outline" size="sm" onClick={() => onOpenSession(selectedTask.session_id!)}><ExternalLink size={14} /> Open ACP session</Button>}
          {selectedTask.turn_id && <small>Turn {selectedTask.turn_id}</small>}
        </> : <p>Select a graph node to inspect its execution.</p>}
      </aside>
    </div>
    <div className="workflow-lower-grid">
      <section className="workflow-activity"><h2><Activity size={16} /> Execution activity</h2>
        <ol>{[...detail.tasks].sort((a, b) => (a.started_at ?? '').localeCompare(b.started_at ?? '')).map((task) => <li key={`${task.namespace.join('/')}:${task.task_id}`} onClick={() => setSelectedTaskId(task.id)} role="button" tabIndex={0} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') setSelectedTaskId(task.id) }}>
          <span className={`workflow-timeline-dot workflow-${task.status}`} />
          <span><strong>{task.node_name}</strong><small>{task.started_at ? new Date(task.started_at).toLocaleTimeString() : 'Pending'} · {task.status}</small></span>
          {task.session_id && <button onClick={() => onOpenSession(task.session_id!)}>Open session</button>}
        </li>)}</ol>
        {events.length > 0 && <small>{events.length} recent live event{events.length === 1 ? '' : 's'} received</small>}
      </section>
      <section className="workflow-json-panel"><h2>Workflow inputs</h2><pre className="workflow-json">{JSON.stringify(detail.inputs, null, 2)}</pre><h2>Final output</h2><pre className="workflow-json">{JSON.stringify(detail.outputs, null, 2) ?? 'Awaiting completion'}</pre>{detail.error && <pre className="workflow-json workflow-error">{detail.error}</pre>}</section>
    </div>
  </>
}
