import { PanelLeftClose, PanelLeftOpen, Settings, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { Section } from '@/lib/routes'
import { navGroups } from './navigation'

export default function Sidebar({ section, isSettings, activeJobs, mobileOpen, collapsed, onMobileOpenChange, onCollapsedChange, onNavigate, onOpenSettings }: {
  section: string
  isSettings: boolean
  activeJobs: number
  mobileOpen: boolean
  collapsed: boolean
  onMobileOpenChange: (open: boolean) => void
  onCollapsedChange: (collapsed: boolean) => void
  onNavigate: (section: Section) => void
  onOpenSettings: () => void
}) {
  return <>
    <aside id="project-sidebar" className={cn('sidebar', mobileOpen && 'sidebar-open', collapsed && 'sidebar-collapsed')}>
      <div className="project-nav">
        <div className="project-nav-head"><strong>Workspace</strong><button className="icon-button sidebar-toggle" onClick={() => onCollapsedChange(!collapsed)} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!collapsed} aria-controls="project-sidebar">{collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}</button><button className="icon-button close-nav" onClick={() => onMobileOpenChange(false)} aria-label="Close navigation"><X size={17} /></button></div>
        {navGroups.map(({ label: group, items }) => <nav className="main-nav" aria-label={`${group} navigation`} key={group}>
          <span className="sidebar-section-label">{group}</span>
          {items.map(({ section: destination, label, icon: Icon, disabled }) => <button key={destination} aria-label={label} title={disabled ? `${label} (coming soon)` : label} disabled={disabled} aria-current={section === destination ? 'page' : undefined} className={cn('nav-link', section === destination && 'nav-active')} onClick={() => onNavigate(destination)}><Icon size={16} /><span>{label}</span>{destination === 'Jobs' && activeJobs > 0 && <span className="nav-count">{activeJobs}</span>}</button>)}
        </nav>)}
        <div className="sidebar-spacer" />
        <button className="nav-link" aria-label="Settings" title="Settings" aria-current={isSettings ? 'page' : undefined} onClick={onOpenSettings}><Settings size={16} /><span>Settings</span></button>
      </div>
    </aside>
    {mobileOpen && <button aria-label="Close menu" className="mobile-scrim" onClick={() => onMobileOpenChange(false)} />}
  </>
}

