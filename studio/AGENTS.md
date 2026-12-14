# Hiraku Studio: agent guide

Studio is Hiraku's local web application. This directory contains its React and TypeScript frontend.

The HTTP application lives in `src/hiraku/studio/`. Reusable scientific capabilities, agent execution, workflow orchestration and persistence belong to their respective Hiraku packages.

Studio provides an interface to these capabilities rather than implementing them independently.

Read the repository root `AGENTS.md` for project-wide guidance. This file adds Studio-specific conventions.

## Before changing code

- Read `README.md` for setup and `../docs/guides/studio.md` for user-visible behavior and product constraints.
- Inspect existing pages, components, API contracts and backend implementations before introducing new abstractions or dependencies.
- Keep the frontend aligned with the Python API. Shared request and response shapes are described in `src/types/studio.ts` and `src/hiraku/studio/schemas.py`; update both sides when a contract changes.
- Preserve the distinction between project resources, agent profiles, agent sessions, workflow definitions, workflow executions and computational jobs.
- Studio is a local, single-user application. Preserve the ownership and lifecycle boundaries of project files, agent sessions, permissions and worktrees.

## Architectural principles

- Studio is an interface to Hiraku, not a separate scientific execution system.
- Keep reusable scientific and application logic independent of the HTTP application.
- Maintain consistency between Studio, CLI, Python APIs and MCP wherever they expose the same capabilities.
- Reuse existing scientific resource models and authoritative data sources.
- Preserve framework-independent agent execution through `AgentSessions`.
- Do not introduce alternative agent runtimes or workflow engines within the frontend.
- Prefer existing protocol capabilities and established libraries over custom infrastructure.

## Frontend conventions

- Use TypeScript and React function components. Keep types explicit at API and component boundaries.
- Organize product screens and behavior under `src/features/<feature>/`; shared UI primitives stay in `src/components/ui/` and genuinely cross-feature components stay in `src/components/`.
- Keep application composition, shell layout, and route elements under `src/app/`. `src/App.tsx` composes the root outlet; native nested React Router routes are defined in `src/main.tsx`, and layouts render children with `Outlet`.
- Use the shared typed HTTP client in `src/lib/api.ts`. Ordinary server state belongs in project-scoped TanStack Query hooks and keys, not duplicated component state.
- Keep route-level feature selection in React Router elements. Read navigation identity from route parameters and query parameters.
- Keep styles with their owning feature where appropriate; use `src/index.css` and `src/App.css` only for global tokens, typography, accessibility, and shell-wide rules.
- Keep API-facing types in `src/types/` or the owning feature's type module.
- Reuse existing UI primitives in `src/components/ui/` and established styling patterns.
- Keep page-specific styles close to their page and shared styles in `src/index.css` or `src/App.css` as appropriate.
- Treat loading, empty, error, and in-progress states as part of each user flow.
- Keep errors understandable and do not silently discard user input.
- Use the existing API, query, event streaming and routing patterns.
- Use the existing project SSE stream for resource-specific TanStack Query invalidation; do not invalidate project resources for ACP message chunks.
- Avoid duplicating server state in local component state when the query layer already owns it.
- Preserve keyboard access, visible focus, semantic controls and responsive layouts.
- Avoid editing vendored/generated code under `@/components/assistant-ui/` unless the change specifically concerns that integration. The package patch script is `scripts/patch-assistant-ui.mjs`.

## Agent and workflow interfaces

- Distinguish reusable agent profiles from concrete agent sessions and underlying harnesses.
- Derive supported agent functionality from negotiated ACP capabilities rather than hardcoded harness assumptions.
- Reuse existing conversation components, session controls and event projections.
- Keep ACP event projection independent from React rendering and preserve the existing Assistant UI integration.
- Distinguish native ACP subagents from independently managed Hiraku sessions.
- Reuse the existing React Flow integration for workflow and relationship visualization.
- Workflow authoring uses the existing React Flow editor and one canonical declarative definition for its visual and YAML views.
- Keep workflow authoring separate from execution monitoring.
- Where visual and declarative workflow authoring coexist, maintain a single canonical workflow definition.
- Do not implement workflow scheduling, orchestration or execution in the frontend.
- Represent cancellation, interruption, failure and successful completion accurately.
- Preserve human supervision and approval mechanisms.

## Scientific resources

- Present scientific resources using their existing identifiers and relationships.
- Do not duplicate records, datasets, literature references, experiment metrics or computational job state into independent frontend models.
- Distinguish hypotheses, observations, experimental results and verified scientific conclusions.
- Preserve provenance and links between scientific resources wherever available.
- Do not assume that source code, datasets, agents and computational jobs reside on the same machine.

## API and persistence boundaries

- Keep HTTP routes, request and response schemas, serialization and HTTP-specific dependencies in `src/hiraku/studio/`.
- Keep domain rules, validation, execution and persistence in the Python modules that own them.
- Prefer thin route handlers that delegate to existing application capabilities.
- Frontend code should present and submit data through the Studio API rather than accessing project files directly.
- Reuse existing event streaming and persistence mechanisms.
- Do not expose Studio beyond the local machine or weaken safeguards around agent requests, project worktrees or permission prompts.
- Remote computational execution must use explicitly configured environments.
- Do not commit credentials, local databases, build output or machine-specific configuration.

## Development commands

Use Node.js with npm, or Bun where supported. From this directory:

```bash
npm install
npm run dev
npm run lint
npm run build
```

The Vite development server expects the Hiraku Studio API to be running from the repository root; see `README.md`.

`npm run build` type-checks and builds the frontend, writing bundled assets into the Python package. Do not commit those generated assets.

Run focused checks for the code changed, including relevant backend tests when API contracts or application behavior change.
Run frontend unit tests with `npm test` from `studio/`; use `npm run lint` and `npm run build` for frontend validation.

Report which checks were run and any that could not be run.

## Documentation and review

- Update `../docs/guides/studio.md` when changing user-visible Studio behavior, setup, configuration or persistence.
- Keep documentation concise and consistent with the implementation.
- Do not document proposed functionality as already implemented.
- Review the complete diff and avoid unrelated changes.
- Prefer the smallest implementation that satisfies the requirements and preserves existing architectural boundaries.
