import { useState, type FormEvent } from 'react'
import { ArrowLeft, Sparkles } from 'lucide-react'
import PageHeading from '@/components/PageHeading'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import type { Runner } from '@/types/studio'

export default function ChatCreatePage({ runners, onBack, onCreate }: {
  runners: Runner[]
  onBack: () => void
  onCreate: (input: { title: string; objective: string; runner_id: string; agent: string }) => Promise<void>
}) {
  const [runnerId, setRunnerId] = useState('')
  const [agent, setAgent] = useState('codex')
  const [prompt, setPrompt] = useState('')
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError('')
    setPending(true)
    try {
      const objective = prompt.trim()
      const titleText = objective.replace(/\s+/g, ' ')
      const title = titleText.length > 80 ? `${titleText.slice(0, 77).trimEnd()}…` : titleText
      await onCreate({ title, objective, runner_id: runnerId, agent })
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : 'Could not start chat')
    } finally {
      setPending(false)
    }
  }

  return <>
    <PageHeading eyebrow="PRIVATE RESEARCH" title="New chat" description="Start a private conversation with a research agent." action={<Button variant="outline" onClick={onBack}><ArrowLeft size={15} /> Chats</Button>} />
    <form className="chat-create-form" onSubmit={submit}>
      <Label htmlFor="chat-prompt">Message</Label>
      <textarea id="chat-prompt" value={prompt} onChange={(event) => setPrompt(event.target.value)} required rows={5} placeholder="What would you like to work on?" />
      <Label htmlFor="chat-agent">Primary agent</Label>
      <select id="chat-agent" value={agent} onChange={(event) => setAgent(event.target.value)}><option value="codex">Codex</option><option value="claude">Claude Code</option></select>
      <Label htmlFor="chat-runner">Runner</Label>
      <select id="chat-runner" value={runnerId} onChange={(event) => setRunnerId(event.target.value)} required><option value="">Choose a runner</option>{runners.filter((runner) => runner.online).map((runner) => <option key={runner.id} value={runner.id}>{runner.name}</option>)}</select>
      {error && <p className="form-error" role="alert">{error}</p>}
      {!runners.some((runner) => runner.online) && <p className="muted-copy">No online runners are available. Connect a runner before starting a chat.</p>}
      <Button disabled={pending || !runnerId || !prompt.trim()}><Sparkles size={15} />{pending ? 'Starting…' : 'Start chat'}</Button>
    </form>
  </>
}
