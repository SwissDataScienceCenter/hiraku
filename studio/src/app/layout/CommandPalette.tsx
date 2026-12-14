import { Command as CommandMenu } from 'cmdk'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { commandEntries } from './navigation'

export default function CommandPalette({ open, onOpenChange, onNavigate }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onNavigate: (section: (typeof commandEntries)[number]['section']) => void
}) {
  return <Dialog open={open} onOpenChange={onOpenChange}><DialogContent className="command-dialog"><DialogHeader><DialogTitle>Go to</DialogTitle><DialogDescription>Search project, workspace, and administration views.</DialogDescription></DialogHeader><CommandMenu label="Studio navigation"><CommandMenu.Input autoFocus aria-label="Search Studio navigation" placeholder="Type a view name…" /><CommandMenu.List className="command-list"><CommandMenu.Empty>No matching views.</CommandMenu.Empty>{commandEntries.map(({ label, section, icon: Icon }) => <CommandMenu.Item key={label} value={label} onSelect={() => { onNavigate(section); onOpenChange(false) }}><Icon size={16} />{label}<kbd>Enter</kbd></CommandMenu.Item>)}</CommandMenu.List></CommandMenu></DialogContent></Dialog>
}
