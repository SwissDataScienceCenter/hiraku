import { Atom, ChevronsUpDown, ChevronRight, CircleHelp, Folder, Menu, Moon, Plus, Search, Sun } from 'lucide-react'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Tooltip as AppTooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import type { ThemeChoice } from '@/lib/theme'
import type { Project } from '@/features/projects/types'

function Brand({ onClick }: { onClick: () => void }) {
  return <button type="button" className="brand-lockup" aria-label="Hiraku Studio home" title="Hiraku Studio home" onClick={onClick}><span className="brand-mark"><Atom size={17} strokeWidth={1.8} /></span><span>hiraku<span className="brand-studio">studio</span></span></button>
}

function ThemeToggle({ theme, setTheme }: { theme: ThemeChoice; setTheme: (choice: ThemeChoice) => void }) {
  const dark = theme === 'dark' || (theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches)
  return <button className="icon-button" aria-label={`Switch to ${dark ? 'light' : 'dark'} theme`} title={`Switch to ${dark ? 'light' : 'dark'} theme`} aria-pressed={dark} onClick={() => setTheme(dark ? 'light' : 'dark')}>
    {dark ? <Sun size={16} /> : <Moon size={16} />}
  </button>
}

export default function Topbar({ project, projects, projectId, breadcrumb, apiStatus, apiLoading, theme, setTheme, onProjectSelect, onHome, onOpenCommand, onOpenHelp, onOpenProjectDialog, onOpenMobileNav, onCreateChat }: {
  project?: Project
  projects: Project[]
  projectId: string
  breadcrumb: string
  apiStatus: string
  apiLoading: boolean
  theme: ThemeChoice
  setTheme: (choice: ThemeChoice) => void
  onProjectSelect: (id: string) => void
  onHome: () => void
  onOpenCommand: () => void
  onOpenHelp: () => void
  onOpenProjectDialog: () => void
  onOpenMobileNav: () => void
  onCreateChat: () => void
}) {
  return <header className="topbar">
    <div className="breadcrumbs"><button className="icon-button mobile-menu" aria-label="Open navigation" onClick={onOpenMobileNav}><Menu size={18} /></button><Brand onClick={onHome} /><span className="header-divider" aria-hidden="true" /><DropdownMenu>
      <DropdownMenuTrigger asChild><button className="header-project-trigger" aria-label={`Select project, current project ${project?.name ?? 'none'}`}>{project?.name ?? 'Projects'}<ChevronsUpDown size={14} aria-hidden="true" /></button></DropdownMenuTrigger>
      <DropdownMenuContent align="start" sideOffset={10} className="header-project-menu">
        <DropdownMenuLabel>Your projects</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={projectId} onValueChange={onProjectSelect}>
          {projects.map((item) => <DropdownMenuRadioItem key={item.id} value={item.id} className="header-project-item"><Folder size={15} aria-hidden="true" /><span>{item.name}</span></DropdownMenuRadioItem>)}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={onOpenProjectDialog}><Plus size={15} aria-hidden="true" />New project</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>{project && <><ChevronRight size={14} aria-hidden="true" /><strong>{breadcrumb}</strong></>}</div>
    <button className="command-trigger navbar-search-trigger" onClick={onOpenCommand}><Search size={16} /> <span>Jump to…</span><kbd>⌘ K</kbd></button>
    <div className="topbar-actions">{project && <button className="topbar-new" onClick={onCreateChat}><Plus size={14} />New session</button>}<TooltipProvider delayDuration={150}><AppTooltip><TooltipTrigger asChild><div className={cn('connection-state', apiStatus === 'Failed to connect' && 'connection-error', apiLoading && 'connection-pending')} role="status" aria-label={`Studio API ${apiStatus.toLowerCase()}`} tabIndex={0}><span />{apiStatus}</div></TooltipTrigger><TooltipContent side="bottom">Studio API · {apiStatus}</TooltipContent></AppTooltip></TooltipProvider><ThemeToggle theme={theme} setTheme={setTheme} /><button className="icon-button" aria-label="Help" title="Help" onClick={onOpenHelp}><CircleHelp size={16} /></button><Avatar className="top-avatar" title="Local Studio account"><AvatarFallback>LR</AvatarFallback></Avatar></div>
  </header>
}
