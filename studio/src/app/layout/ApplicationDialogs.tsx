import { useState, type FormEvent } from 'react'
import { FolderPlus } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { api } from '@/lib/api'
import type { Project } from '@/features/projects/types'

export default function ApplicationDialogs({ helpOpen, onHelpOpenChange, projectOpen, onProjectOpenChange, onProjectCreated, onError }: {
  helpOpen: boolean
  onHelpOpenChange: (open: boolean) => void
  projectOpen: boolean
  onProjectOpenChange: (open: boolean) => void
  onProjectCreated: (project: Project & { path: string }) => Promise<void>
  onError: (message: string) => void
}) {
  const [projectName, setProjectName] = useState('')
  const [projectPath, setProjectPath] = useState('')
  const [creating, setCreating] = useState(false)

  async function createProject(event: FormEvent) {
    event.preventDefault()
    onError('')
    setCreating(true)
    try {
      const project = await api<Project & { path: string }>('/api/v1/projects', {
        method: 'POST',
        body: JSON.stringify({ name: projectName.trim(), path: projectPath.trim(), initialize: true, install_skills: false, install_mcp: false }),
      })
      onProjectOpenChange(false)
      setProjectName('')
      setProjectPath('')
      await onProjectCreated(project)
    } catch (issue) {
      onError(issue instanceof Error ? issue.message : 'Could not open folder')
    } finally {
      setCreating(false)
    }
  }

  return <>
    <Dialog open={helpOpen} onOpenChange={onHelpOpenChange}>
      <DialogContent><DialogHeader><DialogTitle>Studio help</DialogTitle><DialogDescription>Quick tips for working in this research workspace.</DialogDescription></DialogHeader>
        <div className="grid gap-4 text-sm">
          <section><h3 className="font-medium">Agent sessions</h3><p className="text-muted-foreground">Choose New session, select a model, and describe what you want to investigate.</p></section>
          <section><h3 className="font-medium">Records and runs</h3><p className="text-muted-foreground">Browse project records, then use Jobs or Compute to review command runs and agent sessions.</p></section>
          <section><h3 className="font-medium">Quick navigation</h3><p className="text-muted-foreground">Use Jump to… or press ⌘ K to move between workspace sections.</p></section>
          <p className="text-muted-foreground">Chat history stays in the local Studio database. Agent work happens in project worktrees.</p>
        </div>
      </DialogContent>
    </Dialog>
    <Dialog open={projectOpen} onOpenChange={onProjectOpenChange}>
      <DialogContent className="project-dialog-content">
        <DialogHeader><DialogTitle>Create or open a project</DialogTitle><DialogDescription>Choose a local folder. Existing Hiraku projects are registered without changing their files.</DialogDescription></DialogHeader>
        <form className="dialog-form" onSubmit={(event) => void createProject(event)}>
          <Label htmlFor="project-name">Project name</Label>
          <Input id="project-name" autoFocus value={projectName} onChange={(event) => setProjectName(event.target.value)} placeholder="my-project" required />
          <Label htmlFor="project-folder-path">Location</Label>
          <Input id="project-folder-path" value={projectPath} onChange={(event) => setProjectPath(event.target.value)} placeholder="~/hiraku/my-project" required />
          <DialogFooter><Button disabled={creating || !projectName.trim() || !projectPath.trim()}><FolderPlus size={15} /> Create or open project</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  </>
}
