import { Cpu, Sparkles } from 'lucide-react'
import PageHeading from '@/components/PageHeading'
import StatusPill from '@/components/StatusPill'
import { Card } from '@/components/ui/card'
import type { LocalRuntime } from '@/types/studio'

export default function ComputePage({ runners }: { runners: LocalRuntime[] }) {
  const local = runners[0]
  const executors = local?.capabilities.filter((capability) => !capability.startsWith('acp:')) ?? []
  const agents = local?.capabilities.filter((capability) => capability.startsWith('acp:')).map((capability) => capability.slice(4)) ?? []
  return <><PageHeading title="Compute" description="Jobs and agent sessions run from this Studio process using the selected project checkout." />
    <Card className="data-card runners-card"><div className="data-toolbar"><div><h2 className="toolbar-title">This computer</h2><p className="toolbar-subtitle">Local jobs run through PSI/J on this computer.</p></div><StatusPill state={local?.online ? 'online' : 'offline'} /></div><div className="runner-security"><Cpu size={14} /><span>PSI/J executors: {executors.map((name) => name === 'local-detached' ? 'local (detached)' : name).join(', ') || 'Discovering local executors'}</span></div><div className="runner-security"><Sparkles size={14} /><span>ACP agents: {agents.join(', ') || 'Install OpenCode or Bun and configure an agent provider'}</span></div></Card>
  </>
}
