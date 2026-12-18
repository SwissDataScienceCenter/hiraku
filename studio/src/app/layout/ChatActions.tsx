import { useState } from 'react'
import { MoreHorizontal, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { api } from '@/lib/api'
import type { ResearchChat } from '@/types/studio'

export default function ChatActions({ projectId, chat, disabled = false, onDeleted }: {
  projectId: string
  chat: ResearchChat
  disabled?: boolean
  onDeleted: () => void
}) {
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [deleting, setDeleting] = useState(false)

  async function remove() {
    setDeleting(true)
    setError('')
    try {
      const path = `/api/v1/projects/${projectId}/sessions/${chat.id}`
      const deadline = Date.now() + 120_000
      while (true) {
        const result = await api<{ status: string } | undefined>(path, { method: 'DELETE' })
        if (result?.status !== 'stopping') break
        if (Date.now() >= deadline) throw new Error('The agent is still stopping. Try deleting again in a moment.')
        await new Promise((resolve) => window.setTimeout(resolve, 1000))
      }
      setOpen(false)
      onDeleted()
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Could not delete chat')
    } finally {
      setDeleting(false)
    }
  }

  return <>
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button variant="ghost" size="icon" aria-label={`Options for ${chat.title}`} title={`Options for ${chat.title}`} disabled={disabled}><MoreHorizontal size={15} /></Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" side="right">
        <DropdownMenuItem className="text-destructive focus:text-destructive" onSelect={() => setOpen(true)}><Trash2 size={14} /> Delete chat and history</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent><DialogHeader><DialogTitle>Delete “{chat.title}”?</DialogTitle><DialogDescription>Stop only ends the current run and keeps this chat. Delete stops an active agent, then permanently removes this chat, its messages, and agent session history. Worktree files remain in the local project.</DialogDescription></DialogHeader>{error && <p className="form-error" role="alert">{error}</p>}<DialogFooter><Button variant="outline" disabled={deleting} onClick={() => setOpen(false)}>Keep chat</Button><Button variant="destructive" disabled={deleting} onClick={() => void remove()}><Trash2 size={14} />{deleting ? 'Stopping and deleting…' : 'Delete chat'}</Button></DialogFooter></DialogContent>
    </Dialog>
  </>
}
