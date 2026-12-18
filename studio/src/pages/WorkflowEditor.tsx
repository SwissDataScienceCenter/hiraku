import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ComponentProps } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Background, Controls, ReactFlow as Flow, type Connection, type Edge, type Node } from '@xyflow/react'
import { ArrowLeft, Check, Play, Plus, Save } from 'lucide-react'
import PageHeading from '@/components/PageHeading'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { applyStepPositions, connectWorkflowEdge, edgeId, missingWorkflowInputs, nextWorkflowId, reconnectWorkflowEdge, removeWorkflowEdges, removeWorkflowNodes, renameAgent, renameStep, type WorkflowDefinition as Definition } from '@/features/workflows/definition'
import { projectKeys } from '@/features/projects/queries'
import type { LocalRuntime } from '@/types/studio'

type Validated = { definition: Definition; yaml: string; graph: { nodes: { id: string; name: string }[]; edges: { source: string; target: string }[] } }
const blank: Definition = { version: 1, id: 'new-workflow', name: 'New workflow', inputs: { objective: { type: 'text', required: true, description: '' } }, agents: { designer: { agent: 'codex', title: 'Designer' } }, steps: [{ id: 'design', type: 'agent.invoke', agent: 'designer', prompt: '{{ inputs.objective }}', position: { x: 120, y: 100 } }], connections: [], outputs: { result: '{{ steps.design.output }}' } }

type FlowHandlers = {
  onNodesChange: NonNullable<ComponentProps<typeof Flow>['onNodesChange']>
  onEdgesChange: NonNullable<ComponentProps<typeof Flow>['onEdgesChange']>
  onReconnect: NonNullable<ComponentProps<typeof Flow>['onReconnect']>
  onNodeClick: NonNullable<ComponentProps<typeof Flow>['onNodeClick']>
}
const flowHandlersContext = createContext<FlowHandlers | null>(null)

function ReactFlow(props: ComponentProps<typeof Flow>) {
  const handlers = useContext(flowHandlersContext)
  return <Flow {...props}
    onNodesChange={handlers?.onNodesChange ?? props.onNodesChange}
    onEdgesChange={handlers?.onEdgesChange ?? props.onEdgesChange}
    onReconnect={handlers?.onReconnect ?? props.onReconnect}
    onNodeClick={handlers?.onNodeClick ?? props.onNodeClick}
    deleteKeyCode={['Backspace', 'Delete']}
  />
}

export default function WorkflowEditor({ projectId, definitionId, onBack, onRun }: { projectId: string; definitionId?: string; onBack: () => void; onRun: (id: string) => void }) {
  const base = `/api/v1/projects/${projectId}/workflows/definitions`
  const [definition, setDefinition] = useState<Definition>(blank)
  const [yaml, setYaml] = useState('')
  const [inputsDraft, setInputsDraft] = useState(JSON.stringify(blank.inputs, null, 2))
  const [outputsDraft, setOutputsDraft] = useState(JSON.stringify(blank.outputs, null, 2))
  const [mode, setMode] = useState<'visual' | 'yaml'>('visual')
  const [message, setMessage] = useState('')
  const [inputValues, setInputValues] = useState<Record<string, string>>({})
  const [runInputDefinitions, setRunInputDefinitions] = useState<Definition['inputs']>(blank.inputs)
  const [busy, setBusy] = useState(false)
  const [selectedStepId, setSelectedStepId] = useState<string>()
  const runtimeQuery = useQuery({
    queryKey: projectKeys.runtime(projectId),
    queryFn: ({ signal }) => api<LocalRuntime>(`/api/v1/projects/${projectId}/runtime`, { signal }),
    staleTime: 60_000,
  })
  const availableHarnesses = Object.entries(runtimeQuery.data?.agent_details ?? {})
    .filter(([name, info]) => info.status !== 'unavailable' && runtimeQuery.data?.enabled_agents[name])
    .map(([name]) => name)
  useEffect(() => {
    const applyLoaded = (value: Validated) => {
      setDefinition(value.definition)
      setYaml(value.yaml)
      setInputsDraft(JSON.stringify(value.definition.inputs, null, 2))
      setOutputsDraft(JSON.stringify(value.definition.outputs, null, 2))
      setRunInputDefinitions(value.definition.inputs)
    }
    if (!definitionId) { void api<Validated>(`${base}/validate`, { method: 'POST', body: JSON.stringify({ definition: blank }) }).then(applyLoaded).catch((e: Error) => setMessage(e.message)); return }
    void api<Validated>(`${base}/${definitionId}`).then(applyLoaded).catch((e: Error) => setMessage(e.message))
  }, [base, definitionId])

  const nodes: Node[] = useMemo(() => definition.steps.map((step, i) => ({ id: step.id, selected: step.id === selectedStepId, position: step.position ?? { x: 100 + (i % 3) * 220, y: 100 + Math.floor(i / 3) * 150 }, data: { label: <div><strong>{step.id}</strong><div>{step.agent}</div></div> }, style: { padding: 12, borderRadius: 10, background: 'var(--surface-raised)', color: 'var(--text-primary)', border: '1px solid var(--border-subtle)', minWidth: 130 } })), [definition.steps, selectedStepId])
  const edges: Edge[] = useMemo(() => definition.connections.flatMap((connection) => (Array.isArray(connection.from) ? connection.from : [connection.from]).map((source) => ({ id: edgeId(source, connection.to), source, target: connection.to }))), [definition.connections])
  const connect = useCallback((connection: Connection) => {
    if (!connection.source || !connection.target) return
    setDefinition((current) => connectWorkflowEdge(current, connection.source!, connection.target!))
  }, [])
  const onNodesChange: FlowHandlers['onNodesChange'] = useCallback((changes) => {
    const updated = changes.applyTo(nodes)
    const removed = nodes.filter((node) => !updated.some((current) => current.id === node.id)).map((node) => node.id)
    const positions = Object.fromEntries(updated.map((node) => [node.id, node.position]))
    setDefinition((current) => applyStepPositions(removeWorkflowNodes(current, removed), positions))
    setSelectedStepId(updated.find((node) => node.selected)?.id)
  }, [nodes])
  const onEdgesChange: FlowHandlers['onEdgesChange'] = useCallback((changes) => {
    const updated = changes.applyTo(edges)
    const updatedIds = new Set(updated.map((edge) => edge.id))
    const removed = edges.filter((edge) => !updatedIds.has(edge.id)).map((edge) => edge.id)
    if (removed.length) setDefinition((current) => removeWorkflowEdges(current, removed))
  }, [edges])
  const onReconnect: FlowHandlers['onReconnect'] = useCallback((edge, connection) => {
    if (!connection.source || !connection.target) return
    setDefinition((current) => reconnectWorkflowEdge(current, edge, connection.source!, connection.target!))
  }, [])
  const onNodeClick: FlowHandlers['onNodeClick'] = useCallback((_event, node) => setSelectedStepId(node.id), [])
  const flowHandlers = useMemo(() => ({ onNodesChange, onEdgesChange, onReconnect, onNodeClick }), [onEdgesChange, onNodeClick, onNodesChange, onReconnect])
  const setStep = (id: string, key: 'prompt' | 'agent', value: string) => setDefinition((current) => ({ ...current, steps: current.steps.map((step) => step.id === id ? { ...step, [key]: value } : step) }))
  const validate = async (value = definition): Promise<Validated> => api(`${base}/validate`, { method: 'POST', body: JSON.stringify({ definition: value }) })
  const showYaml = async () => {
    try { const value = await validate(); setDefinition(value.definition); setYaml(value.yaml); setMode('yaml'); setMessage('') }
    catch (e) { setMessage(e instanceof Error ? e.message : 'Definition is invalid') }
  }
  const showVisual = async () => {
    try {
      const value = await api<Validated>(`${base}/validate`, { method: 'POST', body: JSON.stringify({ yaml }) })
      setDefinition(value.definition); setYaml(value.yaml); setInputsDraft(JSON.stringify(value.definition.inputs, null, 2)); setOutputsDraft(JSON.stringify(value.definition.outputs, null, 2)); setMode('visual'); setMessage('')
    } catch (e) { setMessage(e instanceof Error ? e.message : 'Definition is invalid') }
  }
  const save = async () => {
    setBusy(true); setMessage('')
    try {
      const result = mode === 'yaml' ? await api<Validated>(`${base}/validate`, { method: 'POST', body: JSON.stringify({ yaml }) }) : await validate()
      const saved = await api<Validated>(`${base}/${result.definition.id}`, { method: 'PUT', body: JSON.stringify({ definition: result.definition }) })
      setDefinition(saved.definition); setYaml(saved.yaml); setInputsDraft(JSON.stringify(saved.definition.inputs, null, 2)); setOutputsDraft(JSON.stringify(saved.definition.outputs, null, 2)); setMessage('Workflow saved and validated.')
    } catch (e) { setMessage(e instanceof Error ? e.message : 'Could not save workflow') } finally { setBusy(false) }
  }
  const run = async () => {
    setBusy(true); setMessage('')
    try {
      const result = mode === 'yaml' ? await api<Validated>(`${base}/validate`, { method: 'POST', body: JSON.stringify({ yaml }) }) : await validate()
      setRunInputDefinitions(result.definition.inputs)
      const missing = missingWorkflowInputs(result.definition.inputs, inputValues)
      if (missing.length) {
        setMessage(`Provide required run input${missing.length > 1 ? 's' : ''}: ${missing.join(', ')}.`)
        return
      }
      const saved = await api<Validated>(`${base}/${result.definition.id}`, { method: 'PUT', body: JSON.stringify({ definition: result.definition }) })
      setDefinition(saved.definition); setYaml(saved.yaml); setInputsDraft(JSON.stringify(saved.definition.inputs, null, 2)); setOutputsDraft(JSON.stringify(saved.definition.outputs, null, 2))
      const execution = await api<{ workflow_id: string }>(`${base}/${saved.definition.id}/run`, { method: 'POST', body: JSON.stringify({ inputs: inputValues }) })
      onRun(execution.workflow_id)
    } catch (e) { setMessage(e instanceof Error ? e.message : 'Could not run workflow') } finally { setBusy(false) }
  }
  const addStep = () => setDefinition((current) => {
    const id = nextWorkflowId('step', current.steps.map((step) => step.id))
    return { ...current, steps: [...current.steps, { id, type: 'agent.invoke', agent: Object.keys(current.agents)[0] ?? '', prompt: '{{ inputs.objective }}', position: { x: 180, y: 250 } }], outputs: current.outputs }
  })
  const selectedStep = definition.steps.find((step) => step.id === selectedStepId)
  const writeInputs = (draft: string) => {
    setInputsDraft(draft)
    try { setDefinition((current) => ({ ...current, inputs: JSON.parse(draft) })); setMessage('') }
    catch { setMessage('Inputs must be valid JSON before saving or running.') }
  }
  const writeOutputs = (draft: string) => {
    setOutputsDraft(draft)
    try { setDefinition((current) => ({ ...current, outputs: JSON.parse(draft) })); setMessage('') }
    catch { setMessage('Outputs must be valid JSON before saving or running.') }
  }
  const invalidJsonDraft = (() => {
    try { JSON.parse(inputsDraft); JSON.parse(outputsDraft); return false } catch { return true }
  })()
  const setStepId = (stepId: string, value: string) => setDefinition((current) => renameStep(current, stepId, value))
  const setAgentName = (agentName: string, value: string) => setDefinition((current) => renameAgent(current, agentName, value))
  return <flowHandlersContext.Provider value={flowHandlers}>
    <PageHeading eyebrow="WORKFLOW DEFINITION" title={definition.name} description="Author a local workflow that compiles to a native LangGraph." action={<Button variant="outline" onClick={onBack}><ArrowLeft size={15} /> Workflows</Button>} />
    <div className="workflow-editor-toolbar">
      <div><Button variant={mode === 'visual' ? 'default' : 'outline'} onClick={() => void showVisual()}>Visual</Button> <Button variant={mode === 'yaml' ? 'default' : 'outline'} onClick={() => void showYaml()}>YAML</Button></div>
      <div><Button variant="outline" disabled={busy || invalidJsonDraft} onClick={() => void save()}><Save size={15} /> Save</Button> <Button disabled={busy || invalidJsonDraft} onClick={() => void run()}><Play size={15} /> Save and run</Button></div>
    </div>
    {message && <div className="inline-error" role="alert">{message}</div>}
    {mode === 'yaml' ? <textarea className="workflow-yaml-editor" aria-label="Workflow YAML" value={yaml} onChange={(event) => setYaml(event.target.value)} /> : <>
      <div className="workflow-author-meta">
        <label>Workflow ID<input value={definition.id} onChange={(event) => setDefinition({ ...definition, id: event.target.value })} /></label>
        <label>Name<input value={definition.name} onChange={(event) => setDefinition({ ...definition, name: event.target.value })} /></label>
        <Button variant="outline" onClick={addStep}><Plus size={14} /> Agent step</Button>
      </div>
      <div className="workflow-author-grid">
        <section className="workflow-author-graph" aria-label="Workflow graph">
          <ReactFlow nodes={nodes} edges={edges} onConnect={connect} onReconnect={onReconnect} fitView>
            <Background color="var(--border-subtle)" /><Controls />
          </ReactFlow>
        </section>
        <aside className="workflow-author-config" aria-label="Workflow configuration">
          <h2>Named agents</h2>
          {Object.entries(definition.agents).map(([name, agent]) => {
            const supportedAgent = availableHarnesses.includes(agent.agent)
            return <div className="workflow-author-agent" key={name}>
              <label>Name<input value={name} onChange={(event) => setAgentName(name, event.target.value)} /></label>
              <label>ACP harness<select value={agent.agent} onChange={(event) => setDefinition((current) => ({ ...current, agents: { ...current.agents, [name]: { ...current.agents[name], agent: event.target.value } } }))}>
                {!supportedAgent && <option value={agent.agent} disabled>{agent.agent} (unsupported)</option>}
                {availableHarnesses.map((harness) => {
                  const info = runtimeQuery.data?.agent_details[harness]
                  return <option key={harness} value={harness}>{harness}{info?.status === 'launchable' ? ' (package manager)' : info?.status === 'configured' ? ' (configured)' : info?.status === 'installed' ? '' : ` (unavailable${info?.reason ? `: ${info.reason}` : ''})`}</option>
                })}
              </select></label>
              <label>Title<input value={agent.title} onChange={(event) => setDefinition((current) => ({ ...current, agents: { ...current.agents, [name]: { ...current.agents[name], title: event.target.value } } }))} /></label>
            </div>
          })}
          <Button variant="outline" onClick={() => { const name = nextWorkflowId('agent', Object.keys(definition.agents)); setDefinition((current) => ({ ...current, agents: { ...current.agents, [name]: { agent: availableHarnesses[0] ?? '', title: name } } })) }}><Plus size={14} /> Named agent</Button>
          <h2>{selectedStep ? `Step: ${selectedStep.id}` : 'Steps'}</h2>
          {(selectedStep ? [selectedStep] : definition.steps).map((step) => <div className="workflow-author-step" key={step.id}>
            <label>Step ID<input value={step.id} onChange={(event) => setStepId(step.id, event.target.value)} /></label>
            <label>Agent<select value={step.agent} onChange={(event) => setStep(step.id, 'agent', event.target.value)}>{Object.keys(definition.agents).map((name) => <option key={name}>{name}</option>)}</select></label>
            <label>Prompt<textarea value={step.prompt} onChange={(event) => setStep(step.id, 'prompt', event.target.value)} /></label>
            <Button variant="outline" onClick={() => { setDefinition((current) => removeWorkflowNodes(current, [step.id])); setSelectedStepId(undefined) }}>Remove step</Button>
          </div>)}
          <h2>Inputs and outputs</h2>
          <label>Inputs (JSON)<textarea aria-label="Workflow inputs JSON" value={inputsDraft} onChange={(event) => writeInputs(event.target.value)} /></label>
          <label>Outputs (JSON)<textarea aria-label="Workflow outputs JSON" value={outputsDraft} onChange={(event) => writeOutputs(event.target.value)} /></label>
          <Button variant="outline" disabled={invalidJsonDraft} onClick={() => void validate().then((value) => { setDefinition(value.definition); setYaml(value.yaml); setMessage('Workflow definition is valid.') }).catch((error: Error) => setMessage(error.message))}><Check size={14} /> Validate</Button>
        </aside>
      </div>
    </>}
    <section className="workflow-run-inputs" aria-label="Workflow run inputs">
      <h2>Run inputs</h2>
      {Object.entries(runInputDefinitions).map(([name, input]) => <label key={name}>{name}{input.required && ' *'}<textarea value={inputValues[name] ?? ''} onChange={(event) => setInputValues((current) => ({ ...current, [name]: event.target.value }))} /></label>)}
    </section>
  </flowHandlersContext.Provider>
}
