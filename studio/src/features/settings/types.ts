export type StudioSettings = {
  data_dir: string
  auto_discover_agents: boolean
  wandb_api_key_set: boolean
  wandb_api_key_source: 'environment' | 'studio' | 'netrc' | null
}
