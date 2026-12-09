import type { ReactNode } from 'react'
import { Sparkles } from 'lucide-react'
import { ClaudeLogo, GeminiLogo, OpenAILogo } from '../../@/components/assistant-ui/elements/logos'
import deepseekLogo from '@/assets/deepseek.svg'

export default function modelIcon(id: string, name: string): ReactNode {
  const model = `${id} ${name}`.toLowerCase()
  if (model.includes('deepseek')) return <img src={deepseekLogo} className="size-3.5 shrink-0" alt="" />
  if (model.includes('claude') || model.includes('anthropic')) return <ClaudeLogo className="size-3.5" />
  if (model.includes('gemini') || model.includes('google')) return <GeminiLogo className="size-3.5" />
  if (model.includes('openai') || model.includes('gpt') || model.includes('codex')) return <OpenAILogo className="size-3.5" />
  return <Sparkles size={14} aria-hidden="true" />
}
