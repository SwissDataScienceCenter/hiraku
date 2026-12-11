# Workflows

Hiraku integrates native LangGraph execution with persistent ACP sessions and
Studio monitoring. See the [workflow guide](../../guides/workflows.md) for
examples.

## Workflow context

`WorkflowContext` opens the local Studio services for a registered project. It
provides the project, named ACP sessions, checkpoint storage, and a method to
stream a graph through the existing workflow monitor.

::: hiraku.studio.workflow_context.WorkflowContext
    options:
      show_root_heading: true
      show_root_full_path: false
      show_signature_annotations: true

## Workflow monitoring

`Workflows` records LangGraph task, update, and custom events. Use
`associate_current_task` inside a node when associating an existing ACP session
turn directly.

::: hiraku.studio.workflows.Workflows
    options:
      show_root_heading: true
      show_root_full_path: false
      show_signature_annotations: true

::: hiraku.studio.workflows.associate_current_task
    options:
      show_root_heading: true
      show_root_full_path: false
      show_signature_annotations: true
