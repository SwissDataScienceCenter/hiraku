import { useCallback, useEffect, useMemo, useState } from 'react'
import { Background, Controls, ReactFlow, type Connection, type Edge, type Node } from '@xyflow/react'
import { ArrowLeft, Check, Play, Plus, Save } from 'lucide-react'
import PageHeading from '@/components/PageHeading'
import { Button } from '@/components/ui/button'

type Definition = {
  version: 1; id: string; name: string
  inputs: Record<string, { type: 'text'; required: boolean; description: string }>
  agents: Record<string, { agent: string; title: string }>
  steps: { id: string; type: 'agent.invoke'; agent: string; prompt: string; position?: { x: number; y: number } }[]
  connections: { from: string | string[]; to: string }[]
  outputs: Record<string, string>
}
type Validated = { definition: Definition; yaml: string; graph: { nodes: { id: string; name: string }[]; edges: { source: string; target: string }[] } }
const blank: Definition = { version: 1, id: 'new-workflow', name: 'New workflow', inputs: { objective: { type: 'text', required: true, description: '' } }, agents: { designer: { agent: 'codex', title: 'Designer' } }, steps: [{ id: 'design', type: 'agent.invoke', agent: 'designer', prompt: '{{ inputs.objective }}', position: { x: 120, y: 100 } }], connections: [], outputs: { result: '{{ steps.design.output }}' } }

async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { ...init, credentials: 'include', headers: { 'Content-Type': 'application/json', ...init?.headers } })
  const body = await response.json()
  if (!response.ok) throw new Error(body.detail ?? `Studio API returned ${response.status}`)
  return body as T
}

export default function WorkflowEditor({ projectId, definitionId, onBack, onRun }: { projectId: string; definitionId?: string; onBack: () => void; onRun: (id: string) => void }) {
  const base = `/api/v1/projects/${projectId}/workflows/definitions`
  const [definition, setDefinition] = useState<Definition>(blank)
  const [yaml, setYaml] = useState('')
  const [mode, setMode] = useState<'visual' | 'yaml'>('visual')
  const [message, setMessage] = useState('')
  const [inputValues, setInputValues] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!definitionId) { void api<Validated>(`${base}/validate`, { method: 'POST', body: JSON.stringify({ definition: blank }) }).then((v) => { setDefinition(v.definition); setYaml(v.yaml) }).catch((e: Error) => setMessage(e.message)); return }
    void api<Validated>(`${base}/${definitionId}`).then((v) => { setDefinition(v.definition); setYaml(v.yaml) }).catch((e: Error) => setMessage(e.message))
  }, [base, definitionId])

  const nodes: Node[] = useMemo(() => definition.steps.map((step, i) => ({ id: step.id, position: step.position ?? { x: 100 + (i % 3) * 220, y: 100 + Math.floor(i / 3) * 150 }, data: { label: <div><strong>{step.id}</strong><div>{step.agent}</div></div> }, style: { padding: 12, borderRadius: 10, background: 'var(--surface-raised)', color: 'var(--text-primary)', border: '1px solid var(--border-subtle)', minWidth: 130 } })), [definition.steps])
  const edges: Edge[] = useMemo(() => definition.connections.flatMap((connection) => (Array.isArray(connection.from) ? connection.from : [connection.from]).map((source) => ({ id: `${source}-${connection.to}`, source, target: connection.to }))), [definition.connections])
  const connect = useCallback((connection: Connection) => {
    if (!connection.source || !connection.target) return
    setDefinition((current) => {
      const existing = current.connections.find((item) => item.to === connection.target)
      const others = current.connections.filter((item) => item.to !== connection.target)
      const sources = existing ? (Array.isArray(existing.from) ? existing.from : [existing.from]) : []
      const from = [...new Set([...sources, connection.source!])]
      return { ...current, connections: [...others, { from: from.length === 1 ? from[0] : from, to: connection.target! }] }
    })
  }, [])
  const setStep = (id: string, key: 'prompt' | 'agent', value: string) => setDefinition((current) => ({ ...current, steps: current.steps.map((step) => step.id === id ? { ...step, [key]: value } : step) }))
  const validate = async (value = definition): Promise<Validated> => api(`${base}/validate`, { method: 'POST', body: JSON.stringify({ definition: value }) })
  const showYaml = async () => {
    try { const value = await validate(); setDefinition(value.definition); setYaml(value.yaml); setMode('yaml'); setMessage('') }
    catch (e) { setMessage(e instanceof Error ? e.message : 'Definition is invalid') }
  }
  const showVisual = async () => {
    try {
      const value = await api<Validated>(`${base}/validate`, { method: 'POST', body: JSON.stringify({ yaml }) })
      setDefinition(value.definition); setYaml(value.yaml); setMode('visual'); setMessage('')
    } catch (e) { setMessage(e instanceof Error ? e.message : 'Definition is invalid') }
  }
  const save = async () => {
    setBusy(true); setMessage('')
    try {
      const result = mode === 'yaml' ? await api<Validated>(`${base}/validate`, { method: 'POST', body: JSON.stringify({ yaml }) }) : await validate()
      const saved = await api<Validated>(`${base}/${result.definition.id}`, { method: 'PUT', body: JSON.stringify({ definition: result.definition }) })
      setDefinition(saved.definition); setYaml(saved.yaml); setMessage('Definition validated and saved.')
    } catch (e) { setMessage(e instanceof Error ? e.message : 'Could not save workflow') } finally { setBusy(false) }
  }
  const run = async () => {
    setBusy(true); setMessage('')
    try {
      const result = mode === 'yaml' ? await api<Validated>(`${base}/validate`, { method: 'POST', body: JSON.stringify({ yaml }) }) : await validate()
      const saved = await api<Validated>(`${base}/${result.definition.id}`, { method: 'PUT', body: JSON.stringify({ definition: result.definition }) })
      const execution = await api<{ workflow_id: string }>(`${base}/${saved.definition.id}/run`, { method: 'POST', body: JSON.stringify({ inputs: inputValues }) })
      onRun(execution.workflow_id)
    } catch (e) { setMessage(e instanceof Error ? e.message : 'Could not run workflow') } finally { setBusy(false) }
  }
  const addStep = () => setDefinition((current) => {
    const id = `step-${current.steps.length + 1}`
    return { ...current, steps: [...current.steps, { id, type: 'agent.invoke', agent: Object.keys(current.agents)[0] ?? '', prompt: '{{ inputs.objective }}', position: { x: 180, y: 250 } }], outputs: current.outputs }
  })
  return <>
    <PageHeading eyebrow="WORKFLOW DEFINITION" title={definition.name} description="Author a local workflow that compiles to a native LangGraph." action={<Button variant="outline" onClick={onBack}><ArrowLeft size={15} /> Workflows</Button>} />
    <div className="workflow-editor-toolbar"><div><Button variant={mode === 'visual' ? 'default' : 'outline'} onClick={() => void showVisual()}>Visual</Button> <Button variant={mode === 'yaml' ? 'default' : 'outline'} onClick={() => void showYaml()}>YAML</Button></div><div><Button variant="outline" disabled={busy} onClick={() => void save()}><Save size={15} /> Save and validate</Button> <Button disabled={busy} onClick={() => void run()}><Play size={15} /> Run</Button></div></div>
    {message && <div className="inline-error" role="status">{message}</div>}
    {mode === 'yaml' ? <textarea className="workflow-yaml-editor" aria-label="Workflow YAML" value={yaml} onChange={(event) => setYaml(event.target.value)} /> : <>
      <div className="workflow-author-meta"><label>Workflow ID<input value={definition.id} onChange={(e) => setDefinition({ ...definition, id: e.target.value })} /></label><label>Name<input value={definition.name} onChange={(e) => setDefinition({ ...definition, name: e.target.value })} /></label><Button variant="outline" onClick={addStep}><Plus size={14} /> Agent step</Button></div>
      <div className="workflow-author-grid"><section className="workflow-author-graph"><ReactFlow nodes={nodes} edges={edges} onConnect={connect} fitView><Background color="var(--border-subtle)" /><Controls /></ReactFlow></section><aside className="workflow-author-config"><h2>Named agents</h2>{Object.entries(definition.agents).map(([name, agent]) => <div className="workflow-author-agent" key={name}><label>Name<input value={name} onChange={(e) => { const agents = { ...definition.agents }; delete agents[name]; agents[e.target.value] = agent; setDefinition({ ...definition, agents }) }} /></label><label>ACP harness<input value={agent.agent} onChange={(e) => setDefinition({ ...definition, agents: { ...definition.agents, [name]: { ...agent, agent: e.target.value } } })} /></label><label>Title<input value={agent.title} onChange={(e) => setDefinition({ ...definition, agents: { ...definition.agents, [name]: { ...agent, title: e.target.value } } })} /></label></div>)}<Button variant="outline" onClick={() => { const name = `agent-${Object.keys(definition.agents).length + 1}`; setDefinition({ ...definition, agents: { ...definition.agents, [name]: { agent: 'mock', title: name } } }) }}><Plus size={14} /> Named agent</Button><h2>Steps</h2>{definition.steps.map((step) => <div className="workflow-author-step" key={step.id}><label>Step ID<input value={step.id} onChange={(e) => setDefinition({ ...definition, steps: definition.steps.map((s) => s.id === step.id ? { ...s, id: e.target.value } : s) })} /></label><label>Agent<select value={step.agent} onChange={(e) => setStep(step.id, 'agent', e.target.value)}>{Object.keys(definition.agents).map((name) => <option key={name}>{name}</option>)}</select></label><label>Prompt<textarea value={step.prompt} onChange={(e) => setStep(step.id, 'prompt', e.target.value)} /></label></div>)}<h2>Inputs and outputs</h2><label>Inputs (JSON)<textarea value={JSON.stringify(definition.inputs, null, 2)} onChange={(e) => { try { setDefinition({ ...definition, inputs: JSON.parse(e.target.value) }) } catch { /* edit remains in YAML until valid JSON */ } }} /></label><label>Outputs (JSON)<textarea value={JSON.stringify(definition.outputs, null, 2)} onChange={(e) => { try { setDefinition({ ...definition, outputs: JSON.parse(e.target.value) }) } catch { /* edit remains in YAML until valid JSON */ } }} /></label><h2>Run inputs</h2>{Object.entries(definition.inputs).map(([name, input]) => <label key={name}>{name}{input.required && ' *'}<textarea value={inputValues[name] ?? ''} onChange={(e) => setInputValues({ ...inputValues, [name]: e.target.value })} /></label>)}<Button variant="outline" onClick={() => void validate().then((value) => { setDefinition(value.definition); setYaml(value.yaml); setMessage('Definition is valid.') }).catch((e: Error) => setMessage(e.message))}><Check size={14} /> Validate</Button></aside></div>
    </>}
  </>
}
