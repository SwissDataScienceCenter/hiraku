import { useState, type FormEvent } from 'react'
import { Plus, Send } from 'lucide-react'
import { api } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import type { LocalRuntime, RecordItem } from '@/types/studio'

export default function JobDialog({ projectId, runtime, records, onCreated }: {
  projectId: string
  runtime: LocalRuntime | null
  records: RecordItem[]
  onCreated: () => void
}) {
  const [open, setOpen] = useState(false)
  const executors = runtime?.capabilities.filter((capability) => !capability.startsWith('acp:')) ?? []
  const [executor, setExecutor] = useState('local-detached')
  const selectedExecutor = executors.includes(executor) ? executor : executors[0] ?? ''
  const [recordId, setRecordId] = useState('')
  const [command, setCommand] = useState('python train.py')
  const [error, setError] = useState('')

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError('')
    try {
      await api(`/api/v1/projects/${projectId}/jobs`, {
        method: 'POST',
        body: JSON.stringify({
          executor: selectedExecutor,
          record_id: recordId || null,
          command: command.split(/\s+/).filter(Boolean),
        }),
      })
      setOpen(false)
      onCreated()
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : 'Could not submit job')
    }
  }

  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild><Button><Plus size={15} /> New job</Button></DialogTrigger>
    <DialogContent><DialogHeader><DialogTitle>Submit a job</DialogTitle><DialogDescription>Run this command from the selected local project.</DialogDescription></DialogHeader>
      <form onSubmit={submit} className="dialog-form"><Label htmlFor="job-command">Command</Label><Input id="job-command" value={command} onChange={(event) => setCommand(event.target.value)} placeholder="python train.py --seed 42" required />
        <Label htmlFor="job-executor">Compute environment</Label><select id="job-executor" value={selectedExecutor} onChange={(event) => setExecutor(event.target.value)}>{executors.map((name) => <option key={name} value={name}>{name === 'local-detached' ? 'This computer · local PSI/J' : name}</option>)}</select>
        <Label htmlFor="job-record">Research record</Label><select id="job-record" value={recordId} onChange={(event) => setRecordId(event.target.value)}><option value="">Unattributed</option>{records.map((record) => <option key={record.id} value={record.id}>{record.title || record.id}</option>)}</select>
        {error && <p className="form-error" role="alert">{error}</p>}<DialogFooter><Button disabled={!runtime || !selectedExecutor || !command.trim()}><Send size={15} /> Submit job</Button></DialogFooter>
      </form>
    </DialogContent>
  </Dialog>
}
