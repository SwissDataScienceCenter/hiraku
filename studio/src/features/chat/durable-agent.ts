import {
  HttpAgent,
  runHttpRequest,
  transformHttpEventStream,
  type AgentSubscriber,
  type HttpAgentConfig,
  type RunAgentInput,
  type RunAgentParameters,
} from '@ag-ui/client'
import {
  ExportedMessageRepository,
  type ThreadHistoryAdapter,
} from '@assistant-ui/react'
import { fromAgUiMessages } from '@assistant-ui/react-ag-ui'

export type DurableSession = {
  id: string
  messages: unknown[]
  running: boolean
  runId: string | null
}

type DurableHttpAgentConfig = Omit<HttpAgentConfig, 'url'> & {
  baseUrl: string
}

/** HttpAgent extension for Hiraku runs persisted independently of this stream. */
export class DurableHttpAgent extends HttpAgent {
  readonly baseUrl: string
  private runId: string | undefined
  private readonly runningRunIds = new Map<string, string>()

  constructor({ baseUrl, ...config }: DurableHttpAgentConfig) {
    super({ ...config, url: `${baseUrl}/agui` })
    this.baseUrl = baseUrl
  }

  private sessionUrl(suffix = '') {
    return `${this.baseUrl}/agui${suffix}`
  }

  override run(input: RunAgentInput) {
    this.runId = input.runId
    return super.run(input)
  }

  override connectAgent(
    parameters?: RunAgentParameters,
    subscriber?: AgentSubscriber,
  ) {
    this.runId = this.runningRunIds.get(this.threadId)
    this.abortController = new AbortController()
    return super.connectAgent(parameters, subscriber)
  }

  protected override connect(input: RunAgentInput) {
    const runId = this.runningRunIds.get(input.threadId) ?? input.runId
    return transformHttpEventStream(
      runHttpRequest(() => this.fetch(
        `${this.sessionUrl('/stream')}?run_id=${encodeURIComponent(runId)}`,
        {
          headers: { ...this.headers, Accept: 'text/event-stream' },
          signal: this.abortController.signal,
        },
      )),
      this.debugLogger,
    )
  }

  override abortRun() {
    const runId = this.runId
    if (runId) {
      const cancelUrl = `${this.baseUrl}/prompt/cancel`
      void this.fetch(cancelUrl, {
        method: 'POST',
        headers: { ...this.headers, 'Content-Type': 'application/json' },
        body: JSON.stringify({ client_id: runId }),
        keepalive: true,
      }).catch(() => undefined)
    }
    this.runId = undefined
    super.abortRun()
  }

  override async detachActiveRun() {
    const detached = super.detachActiveRun()
    this.abortController.abort()
    await detached
  }

  async getSession(): Promise<DurableSession> {
    const response = await this.fetch(this.sessionUrl('/thread'), {
      headers: this.headers,
    })
    if (!response.ok) throw new Error(`GET session history failed: ${response.status}`)
    const session = await response.json() as DurableSession
    const sessionId = this.threadId
    if (session.running && session.runId) {
      this.runningRunIds.set(sessionId, session.runId)
    } else {
      this.runningRunIds.delete(sessionId)
    }
    return session
  }
}

/** Hiraku owns transcript persistence, so the client history adapter is read-only. */
export function durableSessionHistory(agent: DurableHttpAgent): ThreadHistoryAdapter {
  return {
    scopeId: agent.threadId,
    async load() {
      const session = await agent.getSession()
      return {
        ...ExportedMessageRepository.fromArray(fromAgUiMessages(session.messages)),
        unstable_resume: session.running,
      }
    },
    async append() {},
  }
}
