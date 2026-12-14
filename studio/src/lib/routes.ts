export type Section = 'Overview' | 'Records' | 'Chats' | 'Jobs' | 'Workflows' | 'Leaderboards' | 'Compute'

export const projectPath = (id: string) => `/projects/${encodeURIComponent(id)}`
export const sectionPath = (id: string, section: Section) => section === 'Overview' ? projectPath(id) : `${projectPath(id)}/${section.toLowerCase()}`
export const recordsPath = (id: string) => `${projectPath(id)}/records`
export const recordPath = (projectId: string, recordId: string) => `${recordsPath(projectId)}/${recordId.split('/').map(encodeURIComponent).join('/')}`
export const chatsPath = (id: string) => `${projectPath(id)}/chats`
export const chatPath = (projectId: string, chatId: string, sessionId: string) => `${chatsPath(projectId)}/${encodeURIComponent(chatId)}?session=${encodeURIComponent(sessionId)}`
