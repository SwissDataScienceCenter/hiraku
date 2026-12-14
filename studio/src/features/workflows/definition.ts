export type WorkflowDefinition = {
  version: 1
  id: string
  name: string
  inputs: Record<string, { type: 'text'; required: boolean; description: string }>
  agents: Record<string, { agent: string; title: string }>
  steps: { id: string; type: 'agent.invoke'; agent: string; prompt: string; position?: { x: number; y: number } }[]
  connections: { from: string | string[]; to: string }[]
  outputs: Record<string, string>
}

export type WorkflowEdge = { id: string; source: string; target: string }

export function missingWorkflowInputs(
  inputs: WorkflowDefinition['inputs'],
  values: Record<string, string>,
) {
  return Object.entries(inputs)
    .filter(([name, input]) => input.required && !values[name]?.trim())
    .map(([name]) => name)
}

export function nextWorkflowId(prefix: string, used: string[]) {
  let index = used.length + 1
  while (used.includes(`${prefix}-${index}`)) index += 1
  return `${prefix}-${index}`
}

export function edgeId(source: string, target: string) {
  return `${encodeURIComponent(source)}->${encodeURIComponent(target)}`
}

export function renameStep(definition: WorkflowDefinition, oldId: string, newId: string) {
  const id = newId.trim()
  const hasOld = definition.steps.some((step) => step.id === oldId)
  if (!id || (hasOld && id !== oldId && definition.steps.some((step) => step.id === id))) return definition
  return {
    ...definition,
    connections: definition.connections.map((connection) => ({
      ...connection,
      from: Array.isArray(connection.from)
        ? connection.from.map((source) => source === oldId ? id : source)
        : connection.from === oldId ? id : connection.from,
      to: connection.to === oldId ? id : connection.to,
    })),
    steps: definition.steps.map((step) => ({
      ...step,
      id: step.id === oldId ? id : step.id,
      prompt: step.prompt.replaceAll(`steps.${oldId}.`, `steps.${id}.`),
    })),
    outputs: Object.fromEntries(Object.entries(definition.outputs).map(([key, value]) => [
      key, value.replaceAll(`steps.${oldId}.`, `steps.${id}.`),
    ])),
  }
}

export function renameAgent(definition: WorkflowDefinition, oldName: string, newName: string) {
  const name = newName.trim()
  if (!name) return definition
  if (!(oldName in definition.agents) && name in definition.agents) {
    return { ...definition, steps: definition.steps.map((step) => step.agent === oldName ? { ...step, agent: name } : step) }
  }
  if (name !== oldName && name in definition.agents) return definition
  const agents = { ...definition.agents }
  const value = agents[oldName]
  delete agents[oldName]
  agents[name] = value
  return {
    ...definition,
    agents,
    steps: definition.steps.map((step) => step.agent === oldName ? { ...step, agent: name } : step),
  }
}

export function removeWorkflowNodes(definition: WorkflowDefinition, removedIds: string[]) {
  const removed = new Set(removedIds)
  return {
    ...definition,
    steps: definition.steps.filter((step) => !removed.has(step.id)),
    connections: definition.connections.flatMap((connection) => {
      if (removed.has(connection.to)) return []
      if (Array.isArray(connection.from)) {
        const sources = connection.from.filter((source) => !removed.has(source))
        return sources.length ? [{ ...connection, from: sources.length === 1 ? sources[0] : sources }] : []
      }
      return removed.has(connection.from) ? [] : [connection]
    }),
  }
}

export function removeWorkflowEdges(definition: WorkflowDefinition, removedEdgeIds: string[]) {
  const removed = new Set(removedEdgeIds)
  return {
    ...definition,
    connections: definition.connections.flatMap((connection) => {
      if (Array.isArray(connection.from)) {
        const sources = connection.from.filter((source) => !removed.has(edgeId(source, connection.to)))
        return sources.length ? [{ ...connection, from: sources.length === 1 ? sources[0] : sources }] : []
      }
      return removed.has(edgeId(connection.from, connection.to)) ? [] : [connection]
    }),
  }
}

export function connectWorkflowEdge(definition: WorkflowDefinition, source: string, target: string) {
  if (!source || !target || source === target) return definition
  const existing = definition.connections.find((connection) => connection.to === target)
  if (!existing) return { ...definition, connections: [...definition.connections, { from: source, to: target }] }
  const sources = Array.isArray(existing.from) ? existing.from : [existing.from]
  const nextSources = [...new Set([...sources, source])]
  return {
    ...definition,
    connections: definition.connections.map((connection) => connection === existing
      ? { ...connection, from: nextSources.length === 1 ? nextSources[0] : nextSources }
      : connection),
  }
}

export function applyStepPositions(definition: WorkflowDefinition, positions: Record<string, { x: number; y: number }>) {
  return {
    ...definition,
    steps: definition.steps.map((step) => positions[step.id] ? { ...step, position: positions[step.id] } : step),
  }
}

export function reconnectWorkflowEdge(definition: WorkflowDefinition, edge: WorkflowEdge, source: string, target: string) {
  if (!source || !target || source === target) return definition
  const withoutOld = removeWorkflowEdges(definition, [edge.id])
  return connectWorkflowEdge(withoutOld, source, target)
}
