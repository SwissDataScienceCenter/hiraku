import { readFile, writeFile } from 'node:fs/promises'

const core = new URL('../node_modules/@assistant-ui/core/', import.meta.url)
const { version } = JSON.parse(await readFile(new URL('package.json', core), 'utf8'))
// shortcut: this covers core 0.3.38 only, remove after a release fixes its inferred metadata union.
if (version !== '0.3.38') process.exit(0)

const sourcePath = new URL('src/react/runtimes/assistant-transport/useAssistantTransportRuntime.ts', core)
const source = await readFile(sourcePath, 'utf8')
const original = `import type { AppendMessage } from "../../../types/message";`
const fixed = `import type { AppendMessage, ThreadMessage } from "../../../types/message";`
const originalMessage = `            metadata: { ...message.metadata, isOptimistic: true },
          }`
const fixedMessage = `            metadata: { ...message.metadata, isOptimistic: true },
          } as ThreadMessage`

if (source.includes(fixedMessage)) process.exit(0)
if (!source.includes(original) || !source.includes(originalMessage)) {
  throw new Error('Unexpected @assistant-ui/core 0.3.38 source; review the type patch.')
}

await writeFile(sourcePath, source.replace(original, fixed).replace(originalMessage, fixedMessage))
