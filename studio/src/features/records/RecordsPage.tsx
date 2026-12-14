import { useState } from 'react'
import { BookOpen, Search } from 'lucide-react'
import PageHeading from '@/components/PageHeading'
import StatusPill from '@/components/StatusPill'
import { Input } from '@/components/ui/input'
import { timeAgo } from '@/lib/time'
import type { RecordItem } from '@/types/studio'

export default function RecordsPage({ records, search, setSearch, onRecord }: {
  records: RecordItem[]
  search: string
  setSearch: (value: string) => void
  onRecord: (record: RecordItem) => void
}) {
  const [filter, setFilter] = useState('all')
  const filtered = filter === 'all' ? records : records.filter((record) => record.type.toLowerCase() === filter)
  const shown = [...filtered].sort((left, right) => right.updated_at.localeCompare(left.updated_at))
  const types = [...new Set(records.map((record) => record.type.toLowerCase()))].sort()
  return <div className="records-page">
    <PageHeading title="Research records" description="Ideas, methods, decisions, and findings that carry your work forward." />
    <div className="record-browser-tools">
      <label className="search-field"><Search size={15} aria-hidden="true" /><Input aria-label="Search records" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search records" /></label>
      <label className="sr-only" htmlFor="record-type">Filter records by type</label>
      <select id="record-type" className="toolbar-select" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">All types</option>{types.map((type) => <option key={type} value={type}>{type}</option>)}</select>
      <span className="record-count">{shown.length} {shown.length === 1 ? 'record' : 'records'}</span>
    </div>
    {shown.length > 0 ? <div className="research-list record-list-view">{shown.map((record) => <button className="research-row research-row-button record-list-row" key={record.id} onClick={() => onRecord(record)}>
      <BookOpen size={16} aria-hidden="true" /><span className="research-row-main"><strong>{record.title || record.id}</strong><span>{record.id} · {record.type}{record.description ? ` · ${record.description}` : ''}</span></span><StatusPill state={record.status} /><time title={new Date(record.updated_at).toLocaleString()} dateTime={record.updated_at}>{timeAgo(record.updated_at)}</time>
    </button>)}</div> : <div className="research-empty"><BookOpen size={19} /><strong>{records.length ? 'No matching records' : 'No research records yet'}</strong><p>{records.length ? 'Try another search or record type.' : 'Create a record with Hiraku CLI or MCP and it will appear here.'}</p></div>}
  </div>
}
