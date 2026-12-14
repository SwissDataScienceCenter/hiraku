import { useState } from 'react'
import type { ColumnDef } from '@tanstack/react-table'
import { Activity, TerminalSquare, X } from 'lucide-react'
import DataTable from '@/components/DataTable'
import PageHeading from '@/components/PageHeading'
import StatusPill from '@/components/StatusPill'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { timeAgo } from '@/lib/time'
import type { RecordItem } from '@/types/studio'
import type { Job } from '@/features/projects/types'

export default function JobsPage({ jobs, records, refresh }: {
  jobs: Job[]
  records: RecordItem[]
  refresh: () => void
}) {
  const [search, setSearch] = useState('')
  const [state, setState] = useState('all')
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null)
  const selectedJob = jobs.find((job) => job.id === selectedJobId)
  const states = [...new Set(jobs.map((job) => job.state.toLowerCase()))].sort()
  const shown = jobs.filter((job) => (state === 'all' || job.state.toLowerCase() === state) && `${job.id} ${job.command.join(' ')} ${job.record_id ?? ''} ${job.executor}`.toLowerCase().includes(search.trim().toLowerCase()))
  const columns: ColumnDef<Job>[] = [
    { id: 'command', header: 'Job', cell: ({ row }) => <div className="command-cell"><TerminalSquare size={15} /><code title={row.original.command.join(' ')}>{row.original.command.join(' ')}</code><span>{row.original.id.slice(0, 8)}</span></div> },
    { id: 'record', header: 'Record', cell: ({ row }) => row.original.record_id ? <span className="type-chip">{records.find((record) => record.id === row.original.record_id)?.title ?? row.original.record_id}</span> : <span className="muted-copy">Unattributed</span> },
    { id: 'executor', header: 'Executor', cell: ({ row }) => <span>{row.original.executor}</span> },
    { id: 'status', header: 'Status', cell: ({ row }) => <StatusPill state={row.original.state} /> },
    { id: 'updated', header: 'Updated', cell: ({ row }) => <time className="table-time" dateTime={row.original.updated_at}>{timeAgo(row.original.updated_at)}</time> },
    { id: 'duration', header: 'Duration', cell: () => <span className="muted-copy" title="Duration is not provided by the Studio API">Unavailable</span> },
    { id: 'details', header: '', cell: ({ row }) => <Button variant="ghost" size="sm" onClick={() => setSelectedJobId(row.original.id)} aria-label={`Open details for ${row.original.command.join(' ')}`}>Details</Button> },
  ]
  const count = (matches: string[]) => jobs.filter((job) => matches.includes(job.state.toLowerCase())).length
  return <div className="jobs-page"><PageHeading title="Jobs" description="Monitor scientific jobs recorded in this project." />
    <div className="jobs-summary" aria-label="Job counts">{[
      ['Total', jobs.length, ''], ['Queued', count(['queued', 'dispatched']), 'pending'], ['Running', count(['starting', 'active', 'running']), 'running'], ['Completed', count(['completed']), 'completed'], ['Failed', count(['failed']), 'failed'],
    ].map(([label, value, tone]) => <div className={tone ? `job-stat ${tone}` : 'job-stat'} key={label as string}><span className="summary-number">{value}</span><span>{label}</span></div>)}</div>
    <div className="jobs-layout"><section className="jobs-table" aria-label="Project jobs"><div className="jobs-toolbar"><div className="search-field"><Activity size={15} /><Input aria-label="Search jobs" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search jobs, records, IDs…" /></div><select aria-label="Filter jobs by status" className="toolbar-select" value={state} onChange={(event) => setState(event.target.value)}><option value="all">All statuses</option>{states.map((item) => <option key={item} value={item}>{item.replaceAll('_', ' ')}</option>)}</select><Button variant="outline" size="sm" onClick={refresh} title="Refresh jobs"><Activity size={14} /> Refresh</Button></div>{shown.length ? <DataTable columns={columns} data={shown} /> : <div className="table-empty"><TerminalSquare size={18} /><strong>{jobs.length ? 'No matching jobs' : 'No jobs recorded'}</strong><span>{jobs.length ? 'Try another search or status.' : 'Jobs recorded for this project will appear here.'}</span></div>}</section>
    {selectedJob && <aside className="job-detail" aria-label="Job details"><header><div><span>JOB DETAILS</span><button className="job-detail-close" aria-label="Close job details" onClick={() => setSelectedJobId(null)}><X size={16} /></button></div><h2>{selectedJob.command.join(' ')}</h2><StatusPill state={selectedJob.state} /></header><dl><div><dt>Record</dt><dd>{records.find((record) => record.id === selectedJob.record_id)?.title ?? selectedJob.record_id ?? 'Unattributed'}</dd></div><div><dt>Executor</dt><dd>{selectedJob.executor}</dd></div><div><dt>Compute host</dt><dd>This computer</dd></div><div><dt>Updated</dt><dd><time dateTime={selectedJob.updated_at}>{new Date(selectedJob.updated_at).toLocaleString()}</time></dd></div><div><dt>Duration</dt><dd>Unavailable</dd></div></dl>{selectedJob.result?.error && <p className="form-error" role="alert">{selectedJob.result.error}</p>}{(['stdout', 'stderr'] as const).map((stream) => <section className="job-log-stream" key={stream}><h3>{stream}</h3><pre>{selectedJob.result?.logs?.[stream] || 'No output available yet.'}</pre></section>)}</aside>}</div>
  </div>
}
