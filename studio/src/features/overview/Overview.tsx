import { ArrowRight, BookOpen, CirclePlay, MessageSquareText } from 'lucide-react'
import PageHeading from '@/components/PageHeading'
import StatusPill from '@/components/StatusPill'
import { Button } from '@/components/ui/button'
import { timeAgo } from '@/lib/time'
import type { RecordItem, ResearchChat } from '@/types/studio'
import type { Job, Project } from '@/features/projects/types'
import type { Section } from '@/lib/routes'

export default function Overview({ project, records, jobs, chats, setSection, onRecord }: {
  project: Project
  records: RecordItem[]
  jobs: Job[]
  chats: ResearchChat[]
  runners: unknown[]
  setSection: (section: Section) => void
  onRecord: (record: RecordItem) => void
  onRefresh: () => void
}) {
  const attention = chats.flatMap((chat) => chat.sessions
    .filter((session) => session.waiting_for_input)
    .map((session) => ({ chat, session })))
  const activeJobs = [...jobs].filter((job) => ['queued', 'dispatched', 'active', 'running'].includes(job.state.toLowerCase()))
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 4)
  const activeSessions = chats.flatMap((chat) => chat.sessions
    .filter((session) => ['queued', 'starting', 'active', 'running', 'cancel_requested'].includes(session.status)))
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 4)
  const recentRecords = [...records].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 5)
  const activity = [
    ...records.map((record) => ({ id: `record:${record.id}`, label: record.title || record.id, detail: `${record.type} record`, time: record.updated_at, kind: 'record' as const, record })),
    ...jobs.map((job) => ({ id: `job:${job.id}`, label: job.command.join(' ') || 'Command run', detail: `${job.state.replaceAll('_', ' ')} · ${job.executor}`, time: job.updated_at, kind: 'job' as const })),
    ...chats.map((chat) => ({ id: `chat:${chat.id}`, label: chat.title || 'Agent session', detail: 'Agent session', time: chat.updated_at, kind: 'chat' as const })),
  ].sort((a, b) => b.time.localeCompare(a.time)).slice(0, 8)

  return <div className="research-home">
    <PageHeading title={project.name} description="Research records, experiments, and agent work in one place." />

    {attention.length > 0 && <section className="research-section" aria-labelledby="for-you-title">
      <header className="research-section-heading"><div><h2 id="for-you-title">For you</h2><p>Agent sessions waiting for your input</p></div></header>
      <div className="research-list">{attention.map(({ chat, session }) => <div className="research-row" key={session.id}>
        <MessageSquareText size={16} aria-hidden="true" />
        <div className="research-row-main"><strong>{chat.title}</strong><span>{session.objective || 'Review this session to continue.'}</span></div>
        <StatusPill state="Waiting for input" />
        <Button variant="ghost" size="sm" onClick={() => setSection('Chats')}>Review <ArrowRight size={14} /></Button>
      </div>)}</div>
    </section>}

    {(activeJobs.length > 0 || activeSessions.length > 0) && <section className="research-section" aria-labelledby="doing-now-title">
      <header className="research-section-heading"><div><h2 id="doing-now-title">Doing now</h2><p>Work currently running in this project</p></div></header>
      <div className="research-list">
        {activeJobs.map((job) => <div className="research-row" key={job.id}><CirclePlay size={16} aria-hidden="true" /><div className="research-row-main"><strong>{job.command.join(' ') || 'Command run'}</strong><span>{job.record_id || 'Project job'} · {job.executor} · {timeAgo(job.updated_at)}</span></div><StatusPill state={job.state} /></div>)}
        {activeSessions.map((session) => <div className="research-row" key={session.id}><MessageSquareText size={16} aria-hidden="true" /><div className="research-row-main"><strong>{session.title || session.objective || 'Agent session'}</strong><span>{session.agent} · Updated {timeAgo(session.updated_at)}</span></div><StatusPill state={session.status} /></div>)}
      </div>
    </section>}

    {recentRecords.length > 0 && <section className="research-section" aria-labelledby="where-stand-title">
      <header className="research-section-heading"><div><h2 id="where-stand-title">Where we stand</h2><p>Recently updated research records</p></div></header>
      <div className="research-list">{recentRecords.map((record) => <button className="research-row research-row-button" key={record.id} onClick={() => onRecord(record)}>
        <BookOpen size={16} aria-hidden="true" /><div className="research-row-main"><strong>{record.title || record.id}</strong><span>{record.id} · {record.type} · Updated {timeAgo(record.updated_at)}</span></div><StatusPill state={record.status} /><ArrowRight size={14} className="research-row-arrow" />
      </button>)}</div>
    </section>}

    {activity.length > 0 && <section className="research-section" aria-labelledby="changed-title">
      <header className="research-section-heading"><div><h2 id="changed-title">What changed</h2><p>Recent record, job, and agent activity</p></div></header>
      <div className="research-list">{activity.map((item) => <div className="research-row" key={item.id}><span className="research-activity-dot" aria-hidden="true" /><div className="research-row-main"><strong>{item.label}</strong><span>{item.detail}</span></div><time dateTime={item.time}>{timeAgo(item.time)}</time></div>)}</div>
    </section>}

    {records.length === 0 && jobs.length === 0 && chats.length === 0 && <div className="research-empty"><BookOpen size={19} /><strong>Your research workspace is ready</strong><p>Records, experiment jobs, and agent sessions will appear here as work is added.</p><Button onClick={() => setSection('Records')}>Browse records</Button></div>}
  </div>
}
