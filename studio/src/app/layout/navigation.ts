import { Activity, Atom, BookOpen, Cpu, Layers3, MessageSquare, Network, TerminalSquare } from 'lucide-react'
import type { Section } from '@/lib/routes'

export const navGroups: { label: string; items: { section: Section; label: string; icon: typeof Atom; disabled?: boolean }[] }[] = [
  { label: 'Project', items: [
    { section: 'Overview', label: 'Overview', icon: Layers3 },
    { section: 'Records', label: 'Records', icon: BookOpen },
    { section: 'Jobs', label: 'Jobs', icon: TerminalSquare },
    { section: 'Workflows', label: 'Workflows', icon: Network },
    { section: 'Leaderboards', label: 'Leaderboards', icon: Activity },
    { section: 'Compute', label: 'Compute', icon: Cpu },
    { section: 'Chats', label: 'Chats', icon: MessageSquare },
  ] },
  { label: 'Recent sessions', items: [] },
]

export const commandEntries = navGroups.flatMap((group) => group.items.filter((item) => !item.disabled))
