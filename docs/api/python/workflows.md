# Workflows

Hiraku integrates native LangGraph execution with persistent ACP sessions and
Studio monitoring. See the [workflow guide](../../guides/workflows.md) for
examples.

## Workflow context

`WorkflowContext` opens the local Studio services for a registered project. It
provides the project, named ACP sessions, checkpoint storage, and a method to
stream a graph through the existing workflow monitor.

::: hiraku.workflows.context.WorkflowContext
    options:
      show_root_heading: true
      show_root_full_path: false
      show_signature_annotations: true

## Workflow monitoring

`Workflows` records LangGraph task, update, and custom events. Use
`associate_current_task` inside a node when associating an existing ACP session
turn directly.

::: hiraku.workflows.monitor.Workflows
    options:
      show_root_heading: true
      show_root_full_path: false
      show_signature_annotations: true

::: hiraku.workflows.monitor.associate_current_task
    options:
      show_root_heading: true
      show_root_full_path: false
      show_signature_annotations: true
