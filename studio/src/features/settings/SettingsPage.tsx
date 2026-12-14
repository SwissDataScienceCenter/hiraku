import { useState, type ReactNode, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Bot, Database, KeyRound, Plus, RefreshCw, Search, Server, Sparkles } from 'lucide-react'
import PageHeading from '@/components/PageHeading'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api } from '@/lib/api'
import { agentName } from '@/lib/agent-name'
import modelIcon from '@/lib/model-icon'
import { projectKeys } from '@/features/projects/keys'
import { settingsKeys, useStudioSettingsQuery } from './queries'
import type { StudioSettings } from './types'
import type { LocalRuntime } from '@/types/studio'

export default function SettingsPage({ projectId, runners }: { projectId: string; runners: LocalRuntime[] }) {
  const queryClient = useQueryClient()
  const settingsQuery = useStudioSettingsQuery()
  const settings = settingsQuery.data
  const runnerRows = runners
  const [runnerId, setRunnerId] = useState('')
  const runner = runnerRows.find((item) => item.id === runnerId) ?? runnerRows.find((item) => item.name === 'This computer') ?? runnerRows[0]
  const agentSettings = runner?.enabled_agents ?? { opencode: true }
  const [agentBusy, setAgentBusy] = useState(false)
  const [refreshingAgents, setRefreshingAgents] = useState(false)
  const [addAgentOpen, setAddAgentOpen] = useState(false)
  const [destination, setDestination] = useState('')
  const [checkedDestination, setCheckedDestination] = useState('')
  const [key, setKey] = useState('')
  const [message, setMessage] = useState('')

  const availableAgents = Object.entries(runner?.agents ?? {}).filter(
    ([name, status]) => name !== 'opencode' && status !== 'unavailable',
  )

  async function saveAgentSettings(next: Record<string, boolean>) {
    if (!runner) return
    setAgentBusy(true)
    try {
      await api(`/api/v1/projects/${projectId}/runtime/agents`, { method: 'PUT', body: JSON.stringify({ agents: next }) })
      queryClient.setQueryData<LocalRuntime>(projectKeys.runtime(projectId), (current) => current ? { ...current, enabled_agents: next } : current)
      setMessage('Agent settings saved.')
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not update agent settings')
    } finally { setAgentBusy(false) }
  }

  async function saveAgentDiscovery(enabled: boolean) {
    setAgentBusy(true)
    try {
      await api('/api/v1/settings', { method: 'PUT', body: JSON.stringify({ auto_discover_agents: enabled }) })
      queryClient.setQueryData<StudioSettings>(settingsKeys.studio(), (current) => current ? { ...current, auto_discover_agents: enabled } : current)
      setMessage('Agent discovery setting saved.')
      return true
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Could not update agent discovery')
      return false
    } finally { setAgentBusy(false) }
  }

  async function refreshAgents() {
    setRefreshingAgents(true)
    try { await queryClient.invalidateQueries({ queryKey: projectKeys.runtime(projectId) }) }
    catch (error) { setMessage(error instanceof Error ? error.message : 'Could not refresh agents') }
    finally { setRefreshingAgents(false) }
  }

  async function enableAgentDiscovery() {
    if (!settings?.auto_discover_agents) {
      if (!await saveAgentDiscovery(true)) return
      setMessage('Autodiscovery enabled. Newly detected agents will appear after the runner refreshes.')
    } else {
      setMessage('Install or configure an ACP agent on this computer; discovered agents will appear after the runner refreshes.')
    }
    setAddAgentOpen(false)
  }

  async function checkDestination() {
    setMessage('')
    setCheckedDestination('')
    try {
      const result = await api<{ data_dir: string }>('/api/v1/settings', { method: 'PUT', body: JSON.stringify({ check_data_dir: destination }) })
      setCheckedDestination(result.data_dir)
      setMessage(`Location is ready: ${result.data_dir}`)
    } catch (error) { setMessage(String(error)) }
  }

  async function moveData() {
    setMessage('')
    try {
      const result = await api<{ data_dir: string; restart_required: string }>('/api/v1/settings', { method: 'PUT', body: JSON.stringify({ data_dir: checkedDestination }) })
      setMessage(`Data moved to ${result.data_dir}. Restart Studio to use it.`)
      queryClient.setQueryData<StudioSettings>(settingsKeys.studio(), (current) => current ? { ...current, data_dir: result.data_dir } : current)
      setCheckedDestination('')
    } catch (error) { setMessage(String(error)); setCheckedDestination('') }
  }

  async function saveKey(event: FormEvent) {
    event.preventDefault()
    setMessage('')
    try {
      await api('/api/v1/settings', { method: 'PUT', body: JSON.stringify({ wandb_api_key: key }) })
      setKey('')
      queryClient.setQueryData<StudioSettings>(settingsKeys.studio(), (current) => current ? { ...current, wandb_api_key_set: Boolean(key.trim()), wandb_api_key_source: key.trim() ? 'studio' : null } : current)
      setMessage('W&B API key saved globally.')
    } catch (error) { setMessage(String(error)) }
  }

  return <div className="settings-page"><PageHeading eyebrow="STUDIO" title="Settings" description="Manage local data and environment settings." />
    <Tabs defaultValue="agents" className="settings-tabs"><TabsList aria-label="Settings sections"><TabsTrigger value="agents"><Bot size={15} /> Agents</TabsTrigger><TabsTrigger value="data"><Database size={15} /> Data</TabsTrigger><TabsTrigger value="ssh"><Server size={15} /> SSH hosts</TabsTrigger><TabsTrigger value="environment"><KeyRound size={15} /> Environment</TabsTrigger></TabsList>
      <TabsContent value="agents"><div className="agent-settings-page">
        <div className="agent-settings-context"><span>Configuring agents for</span><select aria-label="Choose computer" value={runner?.id ?? ''} onChange={(event) => setRunnerId(event.target.value)}>{runnerRows.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><span className={`agent-online-state ${runner?.online ? 'is-online' : ''}`}>{runner?.online ? 'Online' : 'Offline'}</span></div>
        <p className="agent-settings-description">Choose the agents Hiraku Studio can run on this computer and whether they are available in Chats.</p>
        <div className="agent-settings-toolbar">
          <Dialog open={addAgentOpen} onOpenChange={setAddAgentOpen}>
            <DialogTrigger asChild><Button variant="outline" size="sm"><Plus size={14} /> Add agent</Button></DialogTrigger>
            <DialogContent><DialogHeader><DialogTitle>Add an agent</DialogTitle><DialogDescription>Install an ACP-compatible agent on this computer, or configure a custom command with HIRAKU_STUDIO_&lt;NAME&gt;_ACP_COMMAND. With autodiscovery enabled, it will appear here after the runner refreshes.</DialogDescription></DialogHeader><DialogFooter><Button variant="outline" onClick={() => setAddAgentOpen(false)}>Close</Button><Button onClick={() => void enableAgentDiscovery()}>{settings?.auto_discover_agents ? 'Done' : 'Enable autodiscovery'}</Button></DialogFooter></DialogContent>
          </Dialog>
          <Button variant="outline" size="sm" disabled={!runner || refreshingAgents} onClick={() => void refreshAgents()}><RefreshCw size={14} className={refreshingAgents ? 'spin' : ''} /> Refresh</Button>
        </div>
        <div className="agent-settings-list">
          <AgentSettingsRow icon={<Sparkles size={16} />} title="OpenCode" description="Model and mode options come from ACP when a session starts." enabled={agentSettings.opencode ?? runner?.enabled_agents?.opencode ?? true} disabled={agentBusy || !runner} onToggle={(enabled) => void saveAgentSettings({ ...agentSettings, opencode: enabled })} />
          {availableAgents.map(([name]) => {
            const enabled = agentSettings[name] ?? false
            const label = name === 'codex' ? 'OpenAI Codex' : agentName(name)
            const launchable = runner?.agents[name] === 'launchable'
            return <AgentSettingsRow key={name} icon={modelIcon(name, label)} title={label} description={launchable ? 'Downloads and runs the ACP adapter when started' : enabled ? 'Enabled for new chats' : 'Off'} enabled={enabled} disabled={agentBusy || !runner} onToggle={(next) => {
              if (next && launchable && !window.confirm(`Enable ${label}? Hiraku will download and run its ACP adapter when you start a session.`)) return
              void saveAgentSettings({ ...agentSettings, [name]: next })
            }} />
          })}
          {!availableAgents.length && <p className="agent-settings-empty">No ACP agents detected on this computer yet.</p>}
          <AgentSettingsRow icon={<Search size={16} />} title="Show custom agents" description="Include agents configured with HIRAKU_STUDIO_<NAME>_ACP_COMMAND. Supported agents remain available regardless." enabled={settings?.auto_discover_agents ?? true} disabled={agentBusy || !settings} onToggle={(enabled) => void saveAgentDiscovery(enabled)} />
        </div>
      </div></TabsContent>
      <TabsContent value="data"><h2>Data directory</h2><Card className="settings-card"><CardHeader><CardTitle>Current location</CardTitle><CardDescription>{settings?.data_dir ?? 'Loading…'}</CardDescription></CardHeader><CardContent><div className="dialog-form"><Label htmlFor="data-dir">New location</Label><Input id="data-dir" value={destination} onChange={(event) => { setDestination(event.target.value); setCheckedDestination('') }} placeholder="/path/to/hiraku-data" /><div className="settings-actions"><Button type="button" variant="outline" disabled={!destination.trim()} onClick={() => void checkDestination()}>Check location</Button>{checkedDestination === destination && <Button type="button" onClick={() => void moveData()}>Move data here</Button>}</div></div></CardContent></Card></TabsContent>
      <TabsContent value="ssh"><h2>SSH hosts</h2><Card className="settings-card"><CardHeader><CardTitle>Configured hosts</CardTitle><CardDescription>Read from ~/.ssh/config on this computer. Select a host to inspect its options.</CardDescription></CardHeader><CardContent className="ssh-host-list">{settings?.ssh_hosts.length ? settings.ssh_hosts.map(({ name, options }) => <details key={name}><summary>{name}</summary><dl>{Object.entries(options).map(([option, value]) => <div key={option}><dt>{option}</dt><dd>{value}</dd></div>)}</dl></details>) : 'No named hosts found.'}</CardContent></Card></TabsContent>
      <TabsContent value="environment"><h2>Environment</h2><Card className="settings-card"><CardHeader><CardTitle>Weights & Biases</CardTitle><CardDescription>{settings?.wandb_api_key_source === 'environment' ? 'Using WANDB_API_KEY from the Studio process environment.' : settings?.wandb_api_key_source === 'studio' ? 'Using the API key saved in Studio settings (owner-only file permissions).' : settings?.wandb_api_key_source === 'netrc' ? 'Using the password for api.wandb.ai in ~/.netrc.' : 'No key is configured. Add one here, set WANDB_API_KEY in the environment, or add api.wandb.ai to ~/.netrc.'}</CardDescription></CardHeader><CardContent><form className="dialog-form" onSubmit={saveKey}><Label htmlFor="wandb-key">WANDB_API_KEY</Label><Input id="wandb-key" type="password" autoComplete="new-password" value={key} onChange={(event) => setKey(event.target.value)} placeholder="Enter a new key" /><Button disabled={!key.trim()}>Save key</Button></form></CardContent></Card></TabsContent>
    </Tabs>
    {(message || settingsQuery.error) && <p role="status">{message || (settingsQuery.error instanceof Error ? settingsQuery.error.message : 'Could not load Studio settings')}</p>}
  </div>
}

function AgentSettingsRow({ icon, title, description, enabled, disabled, onToggle }: {
  icon: ReactNode
  title: string
  description: string
  enabled: boolean
  disabled: boolean
  onToggle: (enabled: boolean) => void
}) {
  return <div className="agent-settings-row">
    <span className="agent-settings-icon" aria-hidden="true">{icon}</span>
    <span className="agent-settings-copy"><strong>{title}</strong><small>{description}</small></span>
    <button className={`agent-settings-switch ${enabled ? 'is-enabled' : ''}`} type="button" role="switch" aria-label={`Enable ${title}`} aria-checked={enabled} disabled={disabled} onClick={() => onToggle(!enabled)}><span /></button>
  </div>
}
