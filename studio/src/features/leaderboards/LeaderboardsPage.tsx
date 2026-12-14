import { useEffect, useState } from 'react'
import { Activity, ArrowUpDown, ArrowUpRight, LoaderCircle } from 'lucide-react'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from 'recharts'
import PageHeading from '@/components/PageHeading'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { api } from '@/lib/api'

type LeaderboardInfo = { name: string; source_type: 'csv' | 'mlflow' | 'wandb' | 'unknown'; metrics: { name: string; direction?: 'minimize' | 'maximize' }[] | null }
type LeaderboardRun = Record<string, unknown> & { id: string; url?: string | null; record_id?: string | null; metrics?: Record<string, unknown>; params?: Record<string, unknown>; commit?: string | null; timestamp?: string | null }

export default function LeaderboardsPage({ projectId }: { projectId: string }) {
  const [leaderboards, setLeaderboards] = useState<LeaderboardInfo[]>([])
  const [selected, setSelected] = useState('')
  const [runs, setRuns] = useState<LeaderboardRun[]>([])
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [loaded, setLoaded] = useState(false)
  const [runsLoaded, setRunsLoaded] = useState(false)
  const [sort, setSort] = useState<{ key: string; descending: boolean }>({ key: 'timestamp', descending: true })
  const [chartMetric, setChartMetric] = useState('')
  const [showDetails, setShowDetails] = useState(false)
  const [showAllRuns, setShowAllRuns] = useState(false)
  const names = leaderboards.map((item) => item.name)
  const leaderboard = leaderboards.find((item) => item.name === selected)
  const discoveredMetrics = [...new Set(runs.flatMap((run) => Object.keys(run.metrics ?? {})))]
  const metricColumns = [...new Set([...(leaderboard?.metrics?.map((metric) => metric.name) ?? []), ...discoveredMetrics])]
  const selectedChartMetric = metricColumns.includes(chartMetric) ? chartMetric : metricColumns[0] ?? ''
  const chartRuns = [...runs]
    .filter((run) => typeof run.metrics?.[selectedChartMetric] === 'number')
    .sort((a, b) => String(a.timestamp ?? '').localeCompare(String(b.timestamp ?? '')))
    .map((run, index) => ({ ...run, chartNumber: index + 1, chartValue: run.metrics?.[selectedChartMetric] as number }))
  const valueFor = (run: Record<string, unknown>, key: string) => key.startsWith('metric:')
    ? ((run.metrics as Record<string, unknown> | undefined)?.[key.slice(7)])
    : run[key]
  const formatMetric = (value: unknown) => typeof value === 'number'
    ? new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 }).format(value)
    : String(value ?? '—')
  const formatTimestamp = (value: unknown) => {
    if (typeof value !== 'string') return '—'
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(date)
  }
  const sortedRuns = sort.key ? [...runs].sort((a, b) => {
    const left = valueFor(a, sort.key) ?? ''
    const right = valueFor(b, sort.key) ?? ''
    const result = typeof left === 'number' && typeof right === 'number'
      ? left - right
      : String(left).localeCompare(String(right), undefined, { numeric: true, sensitivity: 'base' })
    return sort.descending ? -result : result
  }) : runs
  const tableRuns = showAllRuns ? sortedRuns : sortedRuns.slice(0, 10)
  const sortHeader = (key: string, label: string, descendingByDefault = false) => <th key={key} scope="col" aria-sort={sort.key === key ? sort.descending ? 'descending' : 'ascending' : 'none'}><button className="sort-header" onClick={() => setSort((current) => ({ key, descending: current.key === key ? !current.descending : descendingByDefault }))}>{label}<ArrowUpDown size={12} /></button></th>
  useEffect(() => {
    let active = true
    void api<LeaderboardInfo[]>(`/api/v1/projects/${projectId}/leaderboards`).then((found) => {
      if (!active) return
      setLeaderboards(found)
      setSelected((current) => found.some((item) => item.name === current) ? current : found[0]?.name ?? '')
      setLoaded(true)
    }).catch((issue) => { if (active) { setError(issue instanceof Error ? issue.message : 'Could not load leaderboards'); setLoaded(true) } })
    return () => { active = false }
  }, [projectId, retry])
  useEffect(() => {
    if (!selected) return
    let active = true
    void api<LeaderboardRun[]>(`/api/v1/projects/${projectId}/leaderboards/${encodeURIComponent(selected)}/runs`).then((result) => { if (active) { setRuns(result); setRunsLoaded(true) } }).catch((issue) => { if (active) { setError(issue instanceof Error ? issue.message : 'Could not load runs'); setRunsLoaded(true) } })
    return () => { active = false }
  }, [projectId, selected, retry])
  return <><PageHeading title="Leaderboards" description="Compare experiment runs from this project's configured tracking sources." action={<Button variant="outline" onClick={() => { setError(''); setRetry((value) => value + 1) }}><Activity size={14} /> Refresh</Button>} />
    {error && <div className="inline-error" role="alert"><span>{error}</span><Button variant="outline" size="sm" onClick={() => { setError(''); setLoaded(false); setRunsLoaded(false); setSelected(''); setRetry((value) => value + 1) }}>Retry</Button></div>}
    {!loaded ? <div className="project-data-state"><LoaderCircle className="spin" size={18} /><span>Loading leaderboards…</span></div> : error ? null : names.length ? <Card className="data-card"><div className="data-toolbar"><div><h2 className="toolbar-title">{selected || 'Runs'}</h2><p className="toolbar-subtitle">{runs.length} normalized runs · {leaderboards.find((item) => item.name === selected)?.source_type}</p></div><select className="toolbar-select" aria-label="Choose leaderboard" value={selected} onChange={(event) => { setRunsLoaded(false); setRuns([]); setShowAllRuns(false); setError(''); setSelected(event.target.value) }}>{names.map((name) => <option key={name} value={name}>{name} · {leaderboards.find((item) => item.name === name)?.source_type}</option>)}</select></div>{!runsLoaded ? <div className="project-data-state"><LoaderCircle className="spin" size={18} /><span>Loading runs…</span></div> : runs.length ? <><div className="leaderboard-controls"><label>Metric trend <select className="toolbar-select" aria-label="Choose chart metric" value={selectedChartMetric} onChange={(event) => setChartMetric(event.target.value)}>{metricColumns.map((metric) => <option key={metric} value={metric}>{metric}</option>)}</select></label><Button variant="outline" size="sm" onClick={() => setShowDetails((shown) => !shown)}>{showDetails ? 'Hide details' : 'Show details'}</Button></div>{chartRuns.length > 0 && <Card className="leaderboard-chart"><div className="chart-heading"><strong>{selectedChartMetric}</strong><span>{chartRuns.length} runs</span></div><ResponsiveContainer width="100%" height={210}><LineChart data={chartRuns}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="chartNumber" type="number" domain={[1, "dataMax"]} tickCount={6} tickFormatter={(value) => `#${value}`} /><YAxis width={64} /><ChartTooltip labelFormatter={(value) => { const point = chartRuns.find((item) => item.chartNumber === Number(value)); return point ? `${formatTimestamp(point.timestamp)} · ${String(point.id).slice(0, 8)}` : `Run ${value}` }} formatter={(value) => formatMetric(value)} contentStyle={{ backgroundColor: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, color: "var(--popover-foreground)", padding: "10px 12px" }} labelStyle={{ color: "var(--popover-foreground)" }} itemStyle={{ color: "var(--popover-foreground)" }} wrapperStyle={{ outline: "none" }} /><Line type="monotone" dataKey="chartValue" stroke="var(--primary)" strokeWidth={2} dot={false} activeDot={{ r: 4 }} /></LineChart></ResponsiveContainer></Card>}<div className="data-toolbar run-table-heading"><div><h3>Recent runs</h3><p>{showAllRuns ? `Showing all ${runs.length} runs` : `Showing ${Math.min(10, runs.length)} of ${runs.length} runs`}</p></div><Button variant="outline" size="sm" onClick={() => setShowAllRuns((shown) => !shown)}>{showAllRuns ? "Show recent 10" : `Show all ${runs.length}`}</Button></div><div className="table-wrap"><table className="studio-table"><thead><tr>{sortHeader('id', 'Run')}{sortHeader('record_id', 'Record')}{showDetails && <th scope="col">Parameters</th>}{(showDetails ? metricColumns : selectedChartMetric ? [selectedChartMetric] : []).map((key) => sortHeader(`metric:${key}`, key, leaderboard?.metrics?.find((metric) => metric.name === key)?.direction === 'maximize'))}{showDetails && sortHeader('commit', 'Commit')}{sortHeader('timestamp', 'When', true)}</tr></thead><tbody>{tableRuns.map((run, index) => { const url = typeof run.url === 'string' && /^https?:\/\//i.test(run.url) ? run.url : null; const params = (run.params as Record<string, unknown> | undefined) ?? {}; const preview = Object.entries(params).slice(0, 3).map(([key, value]) => `${key}=${String(value)}`).join(', '); return <tr key={String(run.id ?? index)}><td>{url ? <a href={url} target="_blank" rel="noreferrer" title={String(run.id ?? '—')}>{String(run.id ?? '—').slice(0, 12)}…<ArrowUpRight size={12} /></a> : <strong title={String(run.id ?? '—')}>{String(run.id ?? '—').slice(0, 12)}…</strong>}</td><td>{String(run.record_id ?? '—')}</td>{showDetails && <td title={JSON.stringify(params)}>{preview || '—'}</td>}{(showDetails ? metricColumns : selectedChartMetric ? [selectedChartMetric] : []).map((key) => <td className="numeric-cell" key={key}>{formatMetric(((run.metrics as Record<string, unknown>) ?? {})[key])}</td>)}{showDetails && <td><code>{String(run.commit ?? '—').slice(0, 8)}</code></td>}<td title={String(run.timestamp ?? '—')}>{formatTimestamp(run.timestamp)}</td></tr> })}</tbody></table></div></> : <div className="table-empty"><Activity size={20} /><strong>No runs yet</strong><span>This source is configured. Runs are loaded directly from its configured local or provider source.</span></div>}</Card> : <Card className="empty-large leaderboard-empty"><div className="empty-icon"><Activity size={24} /></div><h2>No leaderboards configured</h2><p>Add a definition under <code>hiraku/leaderboards/</code>. Provider credentials are read from the local Studio API environment.</p><code>hiraku leaderboard create validation --source mlflow</code></Card>}
  </>
}
