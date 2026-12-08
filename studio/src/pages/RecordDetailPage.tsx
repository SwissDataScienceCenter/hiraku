import { ArrowLeft } from 'lucide-react'
import MarkdownContent from '@/components/MarkdownContent'
import PageHeading from '@/components/PageHeading'
import { Button } from '@/components/ui/button'
import type { RecordItem } from '@/types/studio'

export default function RecordDetailPage({ record, records, onBack, onRecord }: {
  record: RecordItem
  records: RecordItem[]
  onBack: () => void
  onRecord: (record: RecordItem) => void
}) {
  const relatedIds = new Set([record.parent_id, ...(record.related_to ?? []), ...records.filter((item) => item.parent_id === record.id).map((item) => item.id)].filter((id): id is string => !!id))
  const related = records.filter((item) => relatedIds.has(item.id))
  return <>
    <PageHeading
      eyebrow={record.type}
      title={record.title || record.id}
      description={record.description || 'Scientific record'}
      action={<Button variant="outline" onClick={onBack}><ArrowLeft size={15} /> All records</Button>}
    />
    <div className="record-page-meta"><span className="record-page-path">{record.id}</span><span>Revision {record.revision}</span><span>Updated <time dateTime={record.updated_at}>{new Date(record.updated_at).toLocaleString()}</time></span></div>
    <article className="markdown-preview record-page-content">
      {record.markdown ? <MarkdownContent>{record.markdown}</MarkdownContent> : <p className="record-body-empty">This record has no written content yet.</p>}
    </article>
    {related.length > 0 && <section className="record-related"><h2>Related records</h2>{related.map((item) => <button key={item.id} onClick={() => onRecord(item)}><span><strong>{item.title || item.id}</strong><span>{item.id}</span></span><span className="type-chip">{item.type}</span></button>)}</section>}
  </>
}
