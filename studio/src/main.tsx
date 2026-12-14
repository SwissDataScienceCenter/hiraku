import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MotionConfig } from 'motion/react'
import { createBrowserRouter, RouterProvider } from 'react-router'
import ProjectLayout from '@/app/layout/ProjectLayout'
import { ChatCreateRoute, ChatDetailRoute, ChatsIndexRoute, ComputeRoute, JobsRoute, LeaderboardsRoute, MissingRoute, OverviewRoute, ProjectDirectoryRoute, RecordsRoute, SettingsRoute, WorkflowsRoute } from '@/app/routes'
import './index.css'
import App from './App.tsx'

const queryClient = new QueryClient()
const router = createBrowserRouter([{
  element: <App />,
  children: [
    {
      element: <ProjectLayout />,
      children: [
        { index: true, element: <ProjectDirectoryRoute />, handle: { page: 'directory' } },
        { path: 'projects/:projectId', children: [
          { index: true, element: <OverviewRoute />, handle: { page: 'overview', section: 'overview' } },
          { path: 'overview', element: <OverviewRoute />, handle: { page: 'overview', section: 'overview' } },
          { path: 'records', element: <RecordsRoute />, handle: { page: 'records', section: 'records' } },
          { path: 'records/*', element: <RecordsRoute />, handle: { page: 'record', section: 'records' } },
          { path: 'chats', element: <ChatsIndexRoute />, handle: { page: 'chats', section: 'chats' } },
          { path: 'chats/new', element: <ChatCreateRoute />, handle: { page: 'chat-create', section: 'chats' } },
          { path: 'chats/:chatId', element: <ChatDetailRoute />, handle: { page: 'chat', section: 'chats' } },
          { path: 'jobs', element: <JobsRoute />, handle: { page: 'jobs', section: 'jobs' } },
          { path: 'workflows', element: <WorkflowsRoute />, handle: { page: 'workflows', section: 'workflows' } },
          { path: 'workflows/:workflowId', element: <WorkflowsRoute />, handle: { page: 'workflow', section: 'workflows' } },
          { path: 'leaderboards', element: <LeaderboardsRoute />, handle: { page: 'leaderboards', section: 'leaderboards' } },
          { path: 'compute', element: <ComputeRoute />, handle: { page: 'compute', section: 'compute' } },
          { path: 'settings', element: <SettingsRoute />, handle: { page: 'settings', section: 'settings' } },
        ] },
        { path: '*', element: <MissingRoute />, handle: { page: 'not-found' } },
      ],
    },
  ],
}])

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}><MotionConfig reducedMotion="user"><RouterProvider router={router} /></MotionConfig></QueryClientProvider>
  </StrictMode>,
)
