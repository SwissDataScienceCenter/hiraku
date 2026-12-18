export type StudioSettings = {
  data_dir: string
  wandb_api_key_set: boolean
  wandb_api_key_source: 'environment' | 'studio' | 'netrc' | null
}
