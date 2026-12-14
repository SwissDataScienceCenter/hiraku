# Hiraku Studio design system

Hiraku Studio is a calm research workspace for people and agents. Use Cairn's
visual principles as a reference for hierarchy and composition while keeping
Hiraku's own records, jobs, workflows, sessions, and compute concepts. This
document describes Hiraku's implementation; it does not define a new product
model.

## Visual foundation

Use the semantic shadcn variables in `studio/src/index.css` for every surface,
text color, border, focus ring, and interactive state. Do not add per-page color
palettes or use raw hex values in component styles.

| Token | Light | Dark |
| --- | --- | --- |
| Background | `#f7f7f5` | `#121211` |
| Surface | `#ffffff` | `#1c1c1a` |
| Subtle | `#f1f0ed` | `#262522` |
| Foreground | `#1c1b19` | `#ebe9e5` |
| Muted | `#6f6b66` | `#aaa59e` |
| Border | `#e4e2de` | `#34322e` |
| Accent | `#0f766e` | `#2dbfae` |

Inter is the interface typeface. Keep the scale consistent: page title 24/32
at 600, section title 16/24 at 600, body 14/22, metadata 12/16, and research
prose 16/28. Do not use interface text below 12px. Use a 4px spacing rhythm,
6px control corners, 10px panel corners, 32px navigation rows, and 44–56px
content rows. The page content should remain readable on wide screens instead
of stretching every text block edge to edge.

Neutral surfaces should dominate. Use teal for the primary action, current
navigation, links, and keyboard focus. Use status colors only to convey status;
show a compact dot beside readable status text. Avoid decorative gradients,
large shadows, dashboard KPI tiles, and outlines around every group.

## Shared shell

Keep the global header quiet and compact. It holds project selection, search,
the context-aware create action, notifications, and the user menu. Project
navigation is flat, collapsible, and uses compact rows. Keep its configuration
centralized in the application layout. The page area owns the route content;
feature pages should not recreate global navigation or another application
header.

Use one `PageHeading` pattern: title, a short description only when it adds
context, and at most one visually primary action. Avoid an eyebrow that merely
repeats the title or section. Secondary actions should be quiet buttons or
contextual menus.

## Page composition

### Overview

Show only information available from Hiraku's current project data. Present
human review needs, active work, recently changed records, and recent activity
as flat sections with clear headings and divided rows. Omit empty sections.
Do not invent progress metrics, findings, or collaboration state. Use links to
open the relevant existing route; avoid repeating navigation links in section
headers.

### Lists and comparisons

Prefer a single search/filter toolbar and flat rows separated by subtle rules.
Use tables only when comparison depends on aligned values, such as leaderboard
metrics or job metadata. Keep the table header quiet, ensure rows have enough
height for scanning, and place optional columns behind existing disclosure
controls. Use a single containing surface where it helps orient a complex data
view; avoid cards nested inside cards.

### Research records and other entities

Use `EntityPageShell`: breadcrumb, title and status, concise author/date
metadata, inline essential properties, collapsed secondary details, readable
content, then linked records and provenance. Let the research document be the
visual center. Keep record prose at 16/28. Do not repeat status, revision, or
timestamps across the header, properties, and details. Where Hiraku supports
an action, make its main action clear and move secondary operations to an
overflow menu. Do not add inert comments or collaboration affordances.

### Agent and execution workspaces

Chat, workflow editing, and log inspection can use full-width split panes when
that supports the task. Preserve the existing assistant controls and execution
details, while using the same neutral surfaces, typography, semantic status,
and spacing as research pages. Keep panes visually related with restrained
dividers; do not turn each pane, message, and tool result into a separate card.
Use monospaced type only for commands, identifiers, and logs, at 12px or larger.

### Settings and project selection

Group settings by their existing tabs and use simple section headings with one
surface for related controls. Present repeated settings as aligned rows rather
than a stack of cards. The project directory should use the same title, search,
and row rhythm as other lists.

## Interaction and accessibility

Use semantic theme variables so light and dark mode stay in parity. Hover and
selected states should be subtle surface changes; reserve accent color for
active or actionable elements. Keep visible keyboard focus, meaningful labels
for icon-only buttons, and text alongside status color. On narrow screens,
preserve the hierarchy and comfortable touch targets while allowing tables and
agent panes to scroll or stack as their existing behavior requires.

Before adding a new component pattern, check `PageHeading`, `EntityPageShell`,
`StatusPill`, and the shared shell styles. Refine those patterns first so
Studio remains one coherent research application.
