import { useState } from 'react'
import { Plus, Search } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { Project } from './types'

export default function ProjectDirectory({ projects, onOpen, onCreate }: {
  projects: Project[]
  onOpen: (id: string) => void
  onCreate: () => void
}) {
  const [query, setQuery] = useState('')
  const visible = projects.filter((project) => `${project.name} ${project.path}`.toLowerCase().includes(query.toLowerCase()))
  return <section className="project-directory">
    <header><div><h1>Your projects</h1><p>Spaces where your team and agents think, share and work together.</p></div><Button onClick={onCreate}><Plus size={15} /> New project</Button></header>
    <label className="project-directory-search"><Search size={15} /><Input aria-label="Search your projects" placeholder="Search your projects" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
    {visible.length ? <div className="project-directory-grid">{visible.map((project) => <button className="project-directory-card" key={project.id} onClick={() => onOpen(project.id)}><strong>{project.name}</strong><span>Local Hiraku project</span><small>Local</small></button>)}</div> : <p className="project-directory-empty">{projects.length ? 'No projects match your search.' : 'No projects yet. Create one to get started.'}</p>}
  </section>
}
