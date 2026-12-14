import { useEffect, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import { createHighlighterCore } from 'shiki/core'
import { createJavaScriptRegexEngine } from 'shiki/engine/javascript'
import githubLight from '@shikijs/themes/github-light'
import 'katex/dist/katex.min.css'

const highlighter = createHighlighterCore({
  themes: [githubLight],
  langs: [],
  engine: createJavaScriptRegexEngine(),
})
const languages = {
  bash: () => import('@shikijs/langs/bash'),
  javascript: () => import('@shikijs/langs/javascript'),
  js: () => import('@shikijs/langs/javascript'),
  json: () => import('@shikijs/langs/json'),
  python: () => import('@shikijs/langs/python'),
  typescript: () => import('@shikijs/langs/typescript'),
  ts: () => import('@shikijs/langs/typescript'),
  yaml: () => import('@shikijs/langs/yaml'),
}

function HighlightedCode({ className, children }: { className?: string; children: string }) {
  const [html, setHtml] = useState('')
  const language = /language-(\w+)/.exec(className ?? '')?.[1]
  useEffect(() => {
    if (!language || !(language in languages)) return
    let current = true
    void highlighter.then(async (engine) => {
      const load = languages[language as keyof typeof languages]
      await engine.loadLanguage((await load()).default)
      return engine.codeToHtml(children, { lang: language, theme: 'github-light' })
    })
      .then((result) => { if (current) setHtml(result) })
      .catch(() => { if (current) setHtml('') })
    return () => { current = false }
  }, [children, language])
  return html
    ? <code className={className} dangerouslySetInnerHTML={{ __html: html.match(/<code[^>]*>([\s\S]*)<\/code>/)?.[1] ?? '' }} />
    : <code className={className}>{children}</code>
}

export default function MarkdownContent({ children, researchDocument = false }: { children: string; researchDocument?: boolean }) {
  const source = researchDocument
    ? children.replace(/^(Background|Conclusion|Evaluation|Findings|Hypothesis|Limitations|Methods|Method|Objective|Protocol|Results|Setup)[ \t]*$/gm, '## $1')
    : children
  return <ReactMarkdown
    remarkPlugins={[remarkGfm, remarkMath]}
    rehypePlugins={[rehypeKatex]}
    components={{ code: ({ className, children: code }) => <HighlightedCode className={className}>{String(code)}</HighlightedCode> }}
  >{source}</ReactMarkdown>
}
