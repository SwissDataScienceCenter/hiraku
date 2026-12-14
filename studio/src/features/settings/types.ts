export type StudioSettings = {
  data_dir: string
  auto_discover_agents: boolean
  ssh_hosts: { name: string; options: Record<string, string> }[]
  wandb_api_key_set: boolean
  wandb_api_key_source: 'environment' | 'studio' | 'netrc' | null
}
