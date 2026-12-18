import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { CircleStop, FlaskConical, GitCompareArrows, LoaderCircle, Mic, Paperclip, Search, Send, SlidersHorizontal, Sparkles, X } from 'lucide-react'
import { WebSpeechDictationAdapter, type DictationAdapter } from '@assistant-ui/react'
import type { ChatPromptAttachment, LocalRuntime, Session } from '@/types/studio'
import { chooseHarness, selectableHarnesses } from '@/features/chat/harnesses'
import { harnessRailLabel, isCurrentSetup, reusePreparationRequest, setupView } from '@/features/chat/initialization'
import { isModeConfigOption, readSessionConfigOptions } from '@/features/chat/config-options'
import type { SessionConfigOption } from '@/features/chat/types'
import { chatSuggestions } from '@/lib/chat-suggestions'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import modelIcon from '@/lib/model-icon'
import { agentName } from '@/lib/agent-name'
import { ComposerBar } from '@/components/assistant-ui/elements/composer'
import {
  ModelSelectorContent, ModelSelectorEffortButton, ModelSelectorList, ModelSelectorRoot,
  ModelSelectorSearch, ModelSelectorTrigger, ModelSelectorValue,
  type ModelOption,
} from '@/components/assistant-ui/elements/model-selector'

const MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
const IMAGE_TYPES = new Set(['image/jpeg', 'image/png', 'image/gif', 'image/webp'])
const TEXT_TYPES = new Set(['text/plain', 'text/markdown', 'text/csv', 'application/json'])
const suggestionIcons: Record<string, typeof Search> = {
  'Find relevant records': Search,
  'Compare experiment results': GitCompareArrows,
  'Plan an experiment': FlaskConical,
}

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
  onPrepare: (input: { agent: string }) => Promise<Session>
  onDiscard: (chatId: string) => Promise<void>
  onCreate: (input: { session_id: string; objective: string; config_options: { config_id: string; value: string }[]; attachments: ChatPromptAttachment[] }) => Promise<void>
}) {
  const runtime = runners.find((item) => item.online)
  const agents = selectableHarnesses(runtime)
  const [agentChoice, setAgentChoice] = useState(() => localStorage.getItem('hiraku-studio-agent') ?? '')
  const selectedAgent = chooseHarness(agents, agentChoice, runtime?.agent_details)
  const agentAvailable = agents.includes(selectedAgent)
  const [objective, setObjective] = useState('')
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [draft, setDraft] = useState<Session | null>(null)
  const [options, setOptions] = useState<SessionConfigOption[]>([])
  const [ready, setReady] = useState(false)
  const [prepareFailed, setPrepareFailed] = useState(false)
  const [setupStateKey, setSetupStateKey] = useState('')
  const [prepareAttempt, setPrepareAttempt] = useState(0)
  const [shouldPrepare, setShouldPrepare] = useState(false)
  const [configSelections, setConfigSelections] = useState<Record<string, string>>({})
  const [attachments, setAttachments] = useState<ChatPromptAttachment[]>([])
  const [attachmentError, setAttachmentError] = useState('')
  const [dictationSession, setDictationSession] = useState<DictationAdapter.Session | null>(null)
  const [dictationPreview, setDictationPreview] = useState('')
  const [dictationError, setDictationError] = useState('')
  const dictationAdapter = useMemo(
    () => WebSpeechDictationAdapter.isSupported() ? new WebSpeechDictationAdapter() : undefined,
    [],
  )
  const dictationBase = useRef('')
  const activeDictation = useRef<DictationAdapter.Session | null>(null)
  const objectiveRef = useRef('')
  const autoSubmit = useRef(false)
  const formRef = useRef<HTMLFormElement>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const submitted = useRef(false)
  const setupRequest = useRef<{ key: string; promise: Promise<Session> } | null>(null)
  const setupActive = useRef(false)
  const activeSetupKey = useRef('')
  const runnerId = runtime?.id
  const setupKey = `${projectId}:${runnerId ?? ''}:${selectedAgent}:${prepareAttempt}`
  const setupIsCurrent = setupStateKey === setupKey
  const currentPrepareFailed = setupIsCurrent && prepareFailed
  const currentError = setupIsCurrent ? error : ''

  useEffect(() => {
    if (!dictationSession) return
    const timer = window.setInterval(() => {
      const status = dictationSession.status
      if (status.type !== 'ended') return
      if (status.reason === 'error') {
        const detail = status.error instanceof Error ? status.error.message : 'Voice dictation could not start'
        setDictationError(detail)
      }
      activeDictation.current = null
      setDictationSession(null)
      setDictationPreview('')
    }, 100)
    return () => window.clearInterval(timer)
  }, [dictationSession])

  useEffect(() => () => activeDictation.current?.cancel(), [])

  function updateObjective(value: string) {
    objectiveRef.current = value
    setObjective(value)
  }

  function startDictation() {
    if (!dictationAdapter || dictationSession) return
    try {
      setDictationError('')
      dictationBase.current = objectiveRef.current
      const session = dictationAdapter.listen()
      activeDictation.current = session
      session.onSpeech((result) => {
        if (!result.isFinal) setDictationPreview(result.transcript)
      })
      session.onSpeechEnd(({ transcript }) => {
        updateObjective(`${dictationBase.current}${dictationBase.current && transcript ? ' ' : ''}${transcript}`)
        setDictationPreview('')
      })
      setDictationSession(session)
    } catch (issue) {
      setDictationError(issue instanceof Error ? issue.message : 'Voice dictation could not start')
    }
  }

  useEffect(() => {
    let active = true
    let stream: EventSource | undefined
    submitted.current = false
    if (!shouldPrepare || !runnerId || !agentAvailable) return

    const timeout = window.setTimeout(() => {
      if (isCurrentSetup(active, activeSetupKey.current, setupKey)) {
        setSetupStateKey(setupKey)
        setPrepareFailed(true)
        setError('No local ACP setup result arrived within 90 seconds. Retry setup.')
        setPending(false)
      }
    }, 90_000)
    const key = setupKey
    const request = reusePreparationRequest(
      setupRequest.current,
      key,
      () => onPrepare({ agent: selectedAgent }),
    )
    setupRequest.current = request
    activeSetupKey.current = key
    setupActive.current = true
    void request.promise.then((chat) => {
      if (!isCurrentSetup(active, activeSetupKey.current, key)) return
      setSetupStateKey(key)
      setDraft(chat)
      const sessionId = chat.id
      stream = new EventSource(`/api/v1/projects/${projectId}/sessions/${sessionId}/events/stream`)
      stream.onmessage = (message) => {
        if (!isCurrentSetup(active, activeSetupKey.current, key)) return
        const event = JSON.parse(message.data) as { kind: string; payload: { options?: SessionConfigOption[]; message?: string } }
        const configOptions = ['session_config_options', 'config_option_update'].includes(event.kind)
          ? readSessionConfigOptions(event.payload)
          : undefined
        if (configOptions !== undefined) {
          setOptions(configOptions)
          setReady(true)
          setPrepareFailed(false)
          setError('')
          window.clearTimeout(timeout)
        } else if (event.kind === 'error') {
          setSetupStateKey(key)
          setError(event.payload.message ?? 'Could not initialize agent')
          setPrepareFailed(true)
          window.clearTimeout(timeout)
          setPending(false)
        }
      }
    }).catch((issue: unknown) => {
      if (isCurrentSetup(active, activeSetupKey.current, key)) {
        setSetupStateKey(key)
        setPrepareFailed(true)
        setError(issue instanceof Error ? issue.message : 'Could not prepare agent')
        window.clearTimeout(timeout)
        setPending(false)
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
  }, [agentAvailable, onDiscard, onPrepare, projectId, runnerId, selectedAgent, setupKey, shouldPrepare])

  const currentOptions = setupIsCurrent ? options : []
  const currentReady = setupIsCurrent && ready
  const modelOption = currentOptions.find((option) => option.type !== 'boolean' && (option.category === 'model' || (/model/i.test(option.id) && !/effort|reasoning|thought/i.test(option.id))))
  const effortOption = currentOptions.find((option) => option.type !== 'boolean' && (option.category === 'thought_level' || /effort|reasoning|thought/i.test(option.id)))
  const modeOption = currentOptions.find((option) => option.type !== 'boolean' && isModeConfigOption(option))
  const modelChoices = useMemo(() => modelOption ? choicesFor(modelOption) : [], [modelOption])
  const effortChoices = useMemo(() => effortOption ? choicesFor(effortOption) : [], [effortOption])
  const selectorView = setupView({
    available: agentAvailable,
    requested: shouldPrepare,
    ready: currentReady,
    failed: currentPrepareFailed,
    hasSelectableModels: modelChoices.length > 0,
  })
  const modelsLoading = selectorView === 'loading'
  const modelPlaceholder = selectorView === 'default-model'
    ? `${agentName(selectedAgent)} · Default model`
    : agentName(selectedAgent)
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
  function requestInitialization() {
    if (!agentAvailable) return
    if (currentPrepareFailed) {
      setError('')
      setPrepareFailed(false)
      setPrepareAttempt((attempt) => attempt + 1)
    }
    setShouldPrepare(true)
  }

  useEffect(() => {
    if (!autoSubmit.current || !draft || !currentReady) return
    autoSubmit.current = false
    formRef.current?.requestSubmit()
  }, [currentReady, draft])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (dictationSession) {
      setPending(true)
      try {
        await dictationSession.stop()
      } catch (issue) {
        setError(issue instanceof Error ? issue.message : 'Could not stop voice dictation')
        setPending(false)
        return
      }
      activeDictation.current = null
      setDictationSession(null)
      setDictationPreview('')
    }
    const submittedObjective = objectiveRef.current
    if (!submittedObjective.trim()) {
      setPending(false)
      return
    }
    if (!draft || !currentReady) {
      setPending(true)
      autoSubmit.current = true
      requestInitialization()
      return
    }
    setError('')
    setPending(true)
    submitted.current = true
    try {
      const config_options = [modelOption, effortOption, modeOption].flatMap((option) => {
        if (!option) return []
        const value = configSelections[option.id] ?? option.currentValue
        return choicesFor(option).some((choice) => choice.value === value) ? [{ config_id: option.id, value }] : []
      })
      await onCreate({
        session_id: draft.id,
        objective: submittedObjective.trim(),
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
        {chatSuggestions.map(({ label, prompt }) => {
          const Icon = suggestionIcons[label]
          return <button key={prompt} type="button" onClick={() => updateObjective(prompt)}><Icon size={14} aria-hidden="true" />{label}</button>
        })}
      </div>
    </div>
    <form ref={formRef} className="chat-create-composer" onSubmit={submit}>
      <label className="sr-only" htmlFor="chat-objective">Research goal</label>
      <ComposerBar className="hiraku-composer flex w-full flex-col gap-0 rounded-xl border-foreground/10 bg-background p-0 transition-colors">
        <textarea
          id="chat-objective"
          autoFocus
          rows={1}
          className="max-h-48 min-h-10 w-full resize-none bg-transparent px-2.5 py-1 text-base leading-6 outline-none placeholder:text-muted-foreground/60"
          value={objective}
          disabled={Boolean(dictationSession)}
          onChange={(event) => updateObjective(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Describe your research goal, ask a question, or outline what you want to explore…"
        />
        {dictationPreview && <p className="px-2.5 text-sm text-muted-foreground" aria-live="polite">{objective}{objective ? ' ' : ''}{dictationPreview}</p>}
        {attachments.length > 0 && <div className="chat-create-attachments">{attachments.map((attachment) => <span key={attachment.id}><Paperclip size={13} />{attachment.name}<button type="button" aria-label={`Remove ${attachment.name}`} onClick={() => setAttachments((current) => current.filter((item) => item.id !== attachment.id))}><X size={13} /></button></span>)}</div>}
        <div className="hiraku-composer-toolbar flex flex-wrap items-center justify-between gap-2 px-1">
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
            <ModelSelectorTrigger
              aria-label="Model and agent"
              size="sm"
              className="h-8 max-w-full rounded-md border-0 bg-transparent px-2 text-xs"
              disabled={!runtime || !agents.length || pending}
              onClick={requestInitialization}
            >
                <ModelSelectorValue truncate={false} showEffort={false} placeholder={!runtime ? 'Local runtime unavailable' : !agents.length ? 'No enabled harness' : modelPlaceholder} />
                {modelsLoading && <LoaderCircle size={13} className="animate-spin text-muted-foreground" aria-hidden="true" />}
              </ModelSelectorTrigger>
              <ModelSelectorContent searchable className="chat-model-popover" style={{ width: 'min(420px, calc(100vw - 24px))', minWidth: 'min(360px, calc(100vw - 24px))' }}>
                <ModelSelectorSearch placeholder="Search models…" />
                <ModelSelectorList
                  railLabel="Agent harnesses"
                  railItems={agents.map((name) => ({
                    id: name,
                    label: harnessRailLabel(agentName(name), runtime?.agent_details[name]?.status),
                    icon: modelIcon(name, agentName(name)),
                    selected: name === selectedAgent,
                    disabled: pending,
                    onSelect: () => {
                      activeSetupKey.current = ''
                      setConfigSelections({})
                      setAgentChoice(name)
                      setDraft(null)
                      setOptions([])
                      setReady(false)
                      setPrepareFailed(false)
                      setError('')
                      localStorage.setItem('hiraku-studio-agent', name)
                    },
                  }))}
                >
                  {selectorView === 'models' ? undefined : <div className="chat-model-setup-message" role={selectorView === 'idle' ? undefined : 'status'}>
                    {selectorView === 'loading' && <><LoaderCircle size={14} className="animate-spin" aria-hidden="true" />Loading models…</>}
                    {selectorView === 'idle' && 'Choose a harness or open this selector to load its model options.'}
                    {selectorView === 'failed' && 'Agent setup failed. Retry setup below.'}
                    {selectorView === 'default-model' && `${agentName(selectedAgent)} does not expose model choices through ACP. Its default model will be used.`}
                    {selectorView === 'unavailable' && 'No enabled ACP harness is available.'}
                  </div>}
                </ModelSelectorList>
              </ModelSelectorContent>
            </ModelSelectorRoot>
            {effortOption && <ModelSelectorEffortButton
              options={effortChoices.map(({ value, name }) => ({ id: value, name }))}
              value={selectedEffortValue}
              onValueChange={(value) => setConfigSelections((current) => ({ ...current, [effortOption.id]: value }))}
              disabled={!currentReady || currentPrepareFailed || pending}
              iconOnly
            />}
            {modeOption && <Select
              value={configSelections[modeOption.id] ?? modeOption.currentValue}
              onValueChange={(value) => setConfigSelections((current) => ({ ...current, [modeOption.id]: value }))}
            >
              <SelectTrigger size="sm" aria-label="Agent mode" className="h-8 max-w-36 border-0 bg-transparent px-2 text-xs">
                <SlidersHorizontal size={13} className="mr-1.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                <SelectValue placeholder="Mode" />
              </SelectTrigger>
              <SelectContent>
                {choicesFor(modeOption).map((choice) => <SelectItem key={choice.value} value={choice.value}>{choice.name}</SelectItem>)}
              </SelectContent>
            </Select>}
          </div>
          <div className="flex items-center gap-1.5">
            <Button type="button" variant="ghost" size="icon" aria-label="Attach a file" title="Attach an image, PDF, or text file" disabled={pending} onClick={() => fileInput.current?.click()}><Paperclip size={15} /></Button>
            {dictationAdapter && (dictationSession
              ? <Button type="button" variant="ghost" size="icon" aria-label="Stop voice dictation" title="Stop voice dictation" onClick={() => void dictationSession.stop()}><CircleStop size={15} /></Button>
              : <Button type="button" variant="ghost" size="icon" aria-label="Start voice dictation" title="Start voice dictation" disabled={pending} onClick={startDictation}><Mic size={15} /></Button>)}
            <Button
              className="chat-create-send"
              type="submit"
              aria-label={pending ? 'Starting session' : 'Start session'}
              aria-busy={pending}
              disabled={pending || !runtime || !agentAvailable || (!dictationSession && !objective.trim() && !dictationPreview.trim())}
            >
              {pending ? <LoaderCircle size={15} className="animate-spin" aria-hidden="true" /> : <Send size={15} aria-hidden="true" />}
            </Button>
          </div>
        </div>
      </ComposerBar>
      <input ref={fileInput} className="sr-only" type="file" multiple accept="image/jpeg,image/png,image/gif,image/webp,application/pdf,text/plain,text/markdown,text/csv,application/json" onChange={(event) => void addAttachments(event.currentTarget.files)} />
      {attachmentError && <p className="form-error" role="alert">{attachmentError}</p>}
      {dictationError && <p className="form-error" role="alert">{dictationError}</p>}
      {currentError && <div className="chat-create-error" role="alert"><p className="form-error">{currentError}</p>{currentPrepareFailed && runtime && agents.length > 0 && <Button type="button" variant="outline" size="sm" onClick={() => { setDraft(null); setOptions([]); setReady(false); requestInitialization() }}>Retry setup</Button>}</div>}
      {!runtime && <p className="muted-copy">The local Studio runtime is unavailable.</p>}
      {runtime && !agents.length && <p className="muted-copy">No available harness is enabled for this project. Check Studio Settings → Agents and refresh discovery.</p>}
    </form>
  </section>
}
