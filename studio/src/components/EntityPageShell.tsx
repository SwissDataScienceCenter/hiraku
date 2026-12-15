import type { ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import StatusPill from '@/components/StatusPill'

export default function EntityPageShell({ breadcrumb, type, title, description, status, metadata, properties, details, children, related }: {
  breadcrumb: { label: string; onClick: () => void }
  type: string
  title: string
  description?: string
  status: string
  metadata: ReactNode
  properties: { label: string; value: ReactNode }[]
  details?: { label: string; value: ReactNode }[]
  children: ReactNode
  related?: ReactNode
}) {
  return <article className="entity-page">
    <nav className="entity-breadcrumb" aria-label="Breadcrumb"><button onClick={breadcrumb.onClick}>{breadcrumb.label}</button><ChevronRight size={14} aria-hidden="true" /><span>{type}</span></nav>
    <header className="entity-header">
      <div className="entity-title-line"><div><p className="entity-type">{type}</p><h1>{title}</h1></div><StatusPill state={status} /></div>
      {description && <p className="entity-description">{description}</p>}
      <div className="entity-metadata">{metadata}</div>
    </header>
    {properties.length > 0 && <dl className="entity-properties">{properties.map((property) => <div key={property.label}><dt>{property.label}</dt><dd>{property.value}</dd></div>)}</dl>}
    {details && details.length > 0 && <details className="entity-details"><summary>Details</summary><dl>{details.map((property) => <div key={property.label}><dt>{property.label}</dt><dd>{property.value}</dd></div>)}</dl></details>}
    <div className="entity-content">{children}</div>
    {related}
  </article>
}
