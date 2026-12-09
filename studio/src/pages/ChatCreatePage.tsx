import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { FlaskConical, GitCompareArrows, LoaderCircle, Paperclip, Search, Send, Sparkles, X } from 'lucide-react'
import type { ChatPromptAttachment, LocalRuntime, ResearchChat } from '@/types/studio'
import { Button } from '@/components/ui/button'
import modelIcon from '@/lib/model-icon'
import { agentName } from '@/lib/agent-name'
import { ComposerBar } from '../../@/components/assistant-ui/elements/composer'
import {
  ModelSelectorContent, ModelSelectorEffortButton, ModelSelectorList, ModelSelectorRoot,
  ModelSelectorSearch, ModelSelectorTrigger, ModelSelectorValue,
  type ModelOption,
} from '../../@/components/assistant-ui/elements/model-selector'

type SessionConfigChoice = { value: string; name: string }
type SessionConfigOption = {
  id: string; name: string; category?: string | null; type?: string
  currentValue: string; options: (SessionConfigChoice | { group: string; name: string; options: SessionConfigChoice[] })[]
}
const MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
const IMAGE_TYPES = new Set(['image/jpeg', 'image/png', 'image/gif', 'image/webp'])
const TEXT_TYPES = new Set(['text/plain', 'text/markdown', 'text/csv', 'application/json'])

async function readAttachment(file: File): Promise<ChatPromptAttachment> {
  if (file.size > MAX_ATTACHMENT_BYTES) throw new Error('Attachments must be 5 MB or smaller')
  const contentType = file.type || 'application/octet-stream'
  if (IMAGE_TYPES.has(contentType) || contentType === 'application/pdf') {
    const bytes = new Uint8Array(await file.arrayBuffer())
    let binary = ''
    for (let offset = 0; offset < bytes.length; offset += 0x8000) binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
    return {
      id: crypto.randomUUID(), name: file.name,
      type: IMAGE_TYPES.has(contentType) ? 'image' : 'document', content_type: contentType,
      content: [{ type: contentType === 'application/pdf' ? 'file' : 'image', data: btoa(binary), mime_type: contentType }],
    }
  }
  if (TEXT_TYPES.has(contentType)) {
    return { id: crypto.randomUUID(), name: file.name, type: 'document', content_type: contentType, content: [{ type: 'text', text: await file.text() }] }
  }
  throw new Error('Attach an image, PDF, or text file')
}

function choicesFor(option: SessionConfigOption) {
  return option.options.flatMap((choice) => 'group' in choice ? choice.options : [choice])
}

export default function ChatCreatePage({ projectId, runners, onPrepare, onDiscard, onCreate }: {
  projectId: string
  runners: LocalRuntime[]
  onBack: () => void
  onPrepare: (input: { agent: string }) => Promise<ResearchChat>
  onDiscard: (chatId: string) => Promise<void>
  onCreate: (input: { chat_id: string; objective: string; config_options: { config_id: string; value: string }[]; attachments: ChatPromptAttachment[] }) => Promise<void>
}) {
  const runtime = runners.find((item) => item.online)
  const agents = (runtime?.capabilities ?? [])
    .filter((capability) => capability.startsWith('acp:'))
    .map((capability) => capability.slice(4))
    .filter((agent) => runtime?.enabled_agents?.[agent] ?? agent === 'opencode')
    .sort((a, b) => a === 'opencode' ? -1 : b === 'opencode' ? 1 : a.localeCompare(b))
  const [agentChoice, setAgentChoice] = useState('opencode')
  const selectedAgent = agents.includes(agentChoice) ? agentChoice : agents.includes('opencode') ? 'opencode' : agents[0] ?? 'opencode'
  const agentAvailable = agents.includes(selectedAgent)
  const [objective, setObjective] = useState('')
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [draft, setDraft] = useState<ResearchChat | null>(null)
  const [options, setOptions] = useState<SessionConfigOption[]>([])
  const [ready, setReady] = useState(false)
  const [prepareFailed, setPrepareFailed] = useState(false)
  const [setupStateKey, setSetupStateKey] = useState('')
  const [prepareAttempt, setPrepareAttempt] = useState(0)
  const [configSelections, setConfigSelections] = useState<Record<string, string>>({})
  const [attachments, setAttachments] = useState<ChatPromptAttachment[]>([])
  const [attachmentError, setAttachmentError] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)
  const submitted = useRef(false)
  const setupRequest = useRef<{ key: string; promise: Promise<ResearchChat> } | null>(null)
  const setupActive = useRef(false)
  const runnerId = runtime?.id
  const setupKey = `${projectId}:${runnerId ?? ''}:${selectedAgent}:${prepareAttempt}`
  const setupIsCurrent = setupStateKey === setupKey
  const currentPrepareFailed = setupIsCurrent && prepareFailed
  const currentError = setupIsCurrent ? error : ''

  useEffect(() => {
    let active = true
    let stream: EventSource | undefined
    submitted.current = false
    if (!runnerId || !agentAvailable) return

    const timeout = window.setTimeout(() => {
      if (active) {
        setSetupStateKey(setupKey)
        setPrepareFailed(true)
        setError('No local ACP setup result arrived within 90 seconds. Retry setup.')
      }
    }, 90_000)
    const key = setupKey
    let request = setupRequest.current
    if (!request || request.key !== key) {
      request = {
        key,
        promise: onPrepare({ agent: selectedAgent }),
      }
      setupRequest.current = request
    }
    setupActive.current = true
    void request.promise.then((chat) => {
      if (!active) return
      setSetupStateKey(key)
      setDraft(chat)
      const sessionId = chat.primary_session_id
      if (!sessionId) throw new Error('Draft has no agent session')
      stream = new EventSource(`/api/v1/projects/${projectId}/sessions/${sessionId}/events/stream`)
      stream.onmessage = (message) => {
        const event = JSON.parse(message.data) as { kind: string; payload: { options?: SessionConfigOption[]; message?: string } }
        if (event.kind === 'session_config_options') {
          setOptions(event.payload.options ?? [])
          setReady(true)
          setPrepareFailed(false)
          setError('')
          window.clearTimeout(timeout)
        } else if (event.kind === 'error') {
          setSetupStateKey(key)
          setError(event.payload.message ?? 'Could not initialize agent')
          setPrepareFailed(true)
          window.clearTimeout(timeout)
        }
      }
    }).catch((issue: unknown) => {
      if (active) {
        setSetupStateKey(key)
        setPrepareFailed(true)
        setError(issue instanceof Error ? issue.message : 'Could not prepare agent')
        window.clearTimeout(timeout)
      }
    })

    return () => {
      active = false
      setupActive.current = false
      window.clearTimeout(timeout)
      stream?.close()
      queueMicrotask(() => {
        if ((setupActive.current && setupRequest.current === request) || submitted.current) return
        void request.promise.then((chat) => onDiscard(chat.id), () => undefined)
      })
    }
  }, [agentAvailable, onDiscard, onPrepare, projectId, runnerId, selectedAgent, setupKey])

  const currentOptions = setupIsCurrent ? options : []
  const currentReady = setupIsCurrent && ready
  const modelsLoading = agentAvailable && !currentReady && !currentPrepareFailed
  const modelOption = currentOptions.find((option) => option.type !== 'boolean' && (option.category === 'model' || (/model/i.test(option.id) && !/effort|reasoning|thought/i.test(option.id))))
  const effortOption = currentOptions.find((option) => option.type !== 'boolean' && (option.category === 'thought_level' || /effort|reasoning|thought/i.test(option.id)))
  const modelChoices = useMemo(() => modelOption ? choicesFor(modelOption) : [], [modelOption])
  const effortChoices = useMemo(() => effortOption ? choicesFor(effortOption) : [], [effortOption])
  const selectedModelValue = modelOption
    ? configSelections[modelOption.id] ?? modelOption.currentValue
    : undefined
  const selectedEffortValue = effortOption ? configSelections[effortOption.id] ?? effortOption.currentValue : undefined
  const selectorModels: ModelOption[] = modelChoices.map((choice) => {
    const [, ...modelParts] = choice.name.split(' / ')
    const name = modelParts.length ? modelParts.join(' / ') : choice.name
    return {
      id: choice.value,
      name,
      icon: modelIcon(choice.value, name),
    }
  })
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!draft || !objective.trim()) return
    setError('')
    setPending(true)
    submitted.current = true
    try {
      const config_options = [modelOption, effortOption].flatMap((option) => {
        if (!option) return []
        const value = configSelections[option.id] ?? option.currentValue
        return choicesFor(option).some((choice) => choice.value === value) ? [{ config_id: option.id, value }] : []
      })
      await onCreate({
        chat_id: draft.id,
        objective: objective.trim(),
        config_options,
        attachments,
      })
    } catch (issue) {
      submitted.current = false
      setError(issue instanceof Error ? issue.message : 'Could not start chat')
    } finally {
      setPending(false)
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      event.currentTarget.form?.requestSubmit()
    }
  }

  async function addAttachments(files: FileList | null) {
    if (!files?.length) return
    setAttachmentError('')
    if (attachments.length + files.length > 5) {
      setAttachmentError('Attach up to five files')
      return
    }
    try {
      const added = await Promise.all(Array.from(files, readAttachment))
      const totalBytes = [...attachments, ...added].reduce((total, attachment) => total + attachment.content.reduce((size, part) => size + (part.type === 'text' ? new Blob([part.text]).size : Math.floor(part.data.length * 3 / 4)), 0), 0)
      if (totalBytes > 10 * 1024 * 1024) throw new Error('Combined attachments must be 10 MB or smaller')
      setAttachments((current) => [...current, ...added])
    } catch (issue) {
      setAttachmentError(issue instanceof Error ? issue.message : 'Could not read attachment')
    } finally {
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  return <section className="chat-session-page chat-create-page">
    <div className="chat-create-hero" aria-labelledby="chat-create-title">
      <div className="chat-create-mark"><Sparkles size={20} /></div>
      <h1 id="chat-create-title">What are we working on?</h1>
      <p>Ask a question, explore an idea, or plan an experiment with your agent.</p>
      <div className="chat-create-suggestions">
        {[
          { label: 'Find relevant records', icon: Search, prompt: 'Find records relevant to my question' },
          { label: 'Compare experiments', icon: GitCompareArrows, prompt: 'Compare recent experiment results' },
          { label: 'Plan an experiment', icon: FlaskConical, prompt: 'Propose a reproducible experiment' },
        ].map(({ label, icon: Icon, prompt }) => <button key={prompt} type="button" onClick={() => setObjective(prompt)}><Icon size={14} aria-hidden="true" />{label}</button>)}
      </div>
    </div>
    <form className="chat-create-composer" onSubmit={submit}>
      <label className="sr-only" htmlFor="chat-objective">Research goal</label>
      <ComposerBar className="flex w-full flex-col gap-2 rounded-2xl border-foreground/10 bg-muted/20 p-3 transition-colors focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/20">
        <textarea
          id="chat-objective"
          autoFocus
          rows={1}
          className="max-h-48 min-h-10 w-full resize-none bg-transparent px-2.5 py-1 text-base leading-6 outline-none placeholder:text-muted-foreground/60"
          value={objective}
          onChange={(event) => setObjective(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Describe your research goal, ask a question, or outline what you want to explore…"
        />
        {attachments.length > 0 && <div className="chat-create-attachments">{attachments.map((attachment) => <span key={attachment.id}><Paperclip size={13} />{attachment.name}<button type="button" aria-label={`Remove ${attachment.name}`} onClick={() => setAttachments((current) => current.filter((item) => item.id !== attachment.id))}><X size={13} /></button></span>)}</div>}
        <div className="flex flex-wrap items-center justify-between gap-2 px-1">
          <div className="flex flex-wrap items-center gap-2">
            <ModelSelectorRoot
              models={selectorModels}
              value={selectedModelValue}
              onValueChange={(value) => {
                if (modelOption && choicesFor(modelOption).some((choice) => choice.value === value)) {
                  setConfigSelections((current) => ({ ...current, [modelOption.id]: value }))
                }
              }}
            >
              <ModelSelectorTrigger aria-label="Model and agent" size="sm" className="h-8 max-w-full rounded-md border-0 bg-transparent px-2 text-xs" disabled={!runtime || !agents.length}>
                <ModelSelectorValue truncate={false} showEffort={false} placeholder={!runtime ? 'Local runtime unavailable' : !agents.length ? 'No agent available' : currentPrepareFailed ? 'Setup failed' : currentReady ? 'Agent default' : 'Loading configuration…'} />
                {modelsLoading && <LoaderCircle size={13} className="animate-spin text-muted-foreground" aria-hidden="true" />}
              </ModelSelectorTrigger>
              <ModelSelectorContent searchable className="chat-model-popover" style={{ width: 'min(420px, calc(100vw - 24px))', minWidth: 'min(360px, calc(100vw - 24px))' }}>
                <ModelSelectorSearch placeholder="Search models…" />
                <ModelSelectorList
                  railLabel="Agent harnesses"
                  railItems={agents.map((name) => ({
                    id: name,
                    label: agentName(name),
                    icon: modelIcon(name, agentName(name)),
                    selected: name === selectedAgent,
                    disabled: pending,
                    onSelect: () => {
                      setConfigSelections({})
                      setAgentChoice(name)
                    },
                  }))}
                />
              </ModelSelectorContent>
            </ModelSelectorRoot>
            {effortOption && <ModelSelectorEffortButton
              options={effortChoices.map(({ value, name }) => ({ id: value, name }))}
              value={selectedEffortValue}
              onValueChange={(value) => setConfigSelections((current) => ({ ...current, [effortOption.id]: value }))}
              disabled={!currentReady || currentPrepareFailed || pending}
              iconOnly
            />}
          </div>
          <div className="flex items-center gap-1.5">
            <Button type="button" variant="ghost" size="icon" aria-label="Attach a file" title="Attach an image, PDF, or text file" disabled={pending} onClick={() => fileInput.current?.click()}><Paperclip size={15} /></Button>
            <Button className="chat-create-send" type="submit" aria-label={pending ? 'Starting session' : 'Start session'} disabled={pending || !runtime || !agents.length || !draft || !objective.trim()}>
              {pending ? 'Starting…' : <Send size={15} />}
            </Button>
          </div>
        </div>
      </ComposerBar>
      <input ref={fileInput} className="sr-only" type="file" multiple accept="image/jpeg,image/png,image/gif,image/webp,application/pdf,text/plain,text/markdown,text/csv,application/json" onChange={(event) => void addAttachments(event.currentTarget.files)} />
      {attachmentError && <p className="form-error" role="alert">{attachmentError}</p>}
      {currentError && <div className="chat-create-error" role="alert"><p className="form-error">{currentError}</p>{currentPrepareFailed && runtime && agents.length > 0 && <Button type="button" variant="outline" size="sm" onClick={() => { setError(''); setPrepareAttempt((attempt) => attempt + 1) }}>Retry setup</Button>}</div>}
      {!runtime && <p className="muted-copy">The local Studio runtime is unavailable.</p>}
      {runtime && !agents.length && <p className="muted-copy">No ACP agents were found on this computer. Install an ACP agent or configure a custom command, then refresh.</p>}
    </form>
  </section>
}
