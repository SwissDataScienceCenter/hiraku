import MarkdownContent from '@/components/MarkdownContent'
import EntityPageShell from '@/components/EntityPageShell'
import { timeAgo } from '@/lib/time'
import type { RecordItem } from '@/types/studio'

export default function RecordDetailPage({ record, records, onBack, onRecord }: {
  record?: RecordItem
  records: RecordItem[]
  onBack: () => void
  onRecord: (record: RecordItem) => void
}) {
  if (!record) return <div className="entity-missing"><h1>Record not found</h1><p>This record is unavailable in the current project.</p><button onClick={onBack}>Back to records</button></div>
  const relatedIds = new Set([record.parent_id, ...(record.related_to ?? []), ...records.filter((item) => item.parent_id === record.id).map((item) => item.id)].filter((id): id is string => !!id))
  const related = records.filter((item) => relatedIds.has(item.id))
  const properties = [{ label: 'Type', value: record.type }]
  const details = [
    { label: 'Record ID', value: <code>{record.id}</code> },
    { label: 'Revision', value: record.revision },
    { label: 'Updated', value: <time dateTime={record.updated_at}>{new Date(record.updated_at).toLocaleString()}</time> },
  ]
  return <EntityPageShell
    breadcrumb={{ label: 'Research records', onClick: onBack }}
    type={record.type}
    title={record.title || record.id}
    description={record.description}
    status={record.status}
    metadata={<span>Updated {timeAgo(record.updated_at)}</span>}
    properties={properties}
    details={details}
    related={related.length > 0 ? <section className="entity-related"><h2>Related records</h2><div className="research-list">{related.map((item) => <button className="research-row research-row-button" key={item.id} onClick={() => onRecord(item)}><span className="research-activity-dot" aria-hidden="true" /><span className="research-row-main"><strong>{item.title || item.id}</strong><span>{item.id} · {item.type}</span></span></button>)}</div></section> : undefined}
  >
    {record.markdown ? <div className="research-document"><MarkdownContent researchDocument>{record.markdown}</MarkdownContent></div> : <p className="record-body-empty">This record has no written content yet.</p>}
  </EntityPageShell>
}
