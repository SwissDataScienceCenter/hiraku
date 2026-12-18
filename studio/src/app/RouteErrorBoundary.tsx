import { useNavigate, useParams, useRouteError, isRouteErrorResponse } from 'react-router'
import { ArrowLeft, Home, RefreshCw, TriangleAlert } from 'lucide-react'
import { Button } from '@/components/ui/button'

export default function RouteErrorBoundary() {
  const error = useRouteError()
  const navigate = useNavigate()
  const { projectId } = useParams()
  const routeError = isRouteErrorResponse(error) ? error : undefined
  const notFound = routeError?.status === 404
  const message = notFound
    ? 'This page may have moved or the address may be incorrect.'
    : 'Something interrupted this view. Try again, or return to your chats.'

  return <main className="flex min-h-[65vh] items-center justify-center p-6">
    <section className="w-full max-w-lg rounded-xl border bg-card p-7 shadow-sm" aria-labelledby="route-error-title">
      <div className="mb-5 grid size-10 place-items-center rounded-lg bg-destructive/10 text-destructive">
        <TriangleAlert size={19} aria-hidden="true" />
      </div>
      <p className="mb-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">Hiraku Studio</p>
      <h1 id="route-error-title" className="text-xl font-semibold tracking-tight">
        {notFound ? 'Page not found' : 'This view hit a problem'}
      </h1>
      <p className="mt-2 text-sm leading-6 text-muted-foreground">
        {routeError?.statusText || message}
      </p>
      {import.meta.env.DEV && error instanceof Error && <details className="mt-5 rounded-lg border bg-muted/30 p-3 text-xs">
        <summary className="cursor-pointer font-medium">Error details</summary>
        <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words text-muted-foreground">{error.stack ?? error.message}</pre>
      </details>}
      <div className="mt-6 flex flex-wrap gap-2">
        <Button onClick={() => navigate(0)}><RefreshCw size={14} />Try again</Button>
        <Button variant="outline" onClick={() => navigate(projectId ? `/projects/${encodeURIComponent(projectId)}/chats` : '/')}>
          {projectId ? <ArrowLeft size={14} /> : <Home size={14} />}
          {projectId ? 'Go to chats' : 'Go to workspace'}
        </Button>
      </div>
    </section>
  </main>
}
