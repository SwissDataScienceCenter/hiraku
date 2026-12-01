# LangGraph graphs

Hiraku exposes tools for operating graphs on a LangGraph Agent Server through
MCP. Configure `HIRAKU_GRAPH_URL` for the server address, then use `graph_list`
and `graph_schema` to discover graphs and their inputs. Use `graph_start`,
`graph_status`, `graph_state`, `graph_resume`, and `graph_cancel` to manage a
thread. `graph_feedback` stores feedback in the server's shared store.

See [MCP tools](mcp.md#run-a-graph-on-langgraph-agent-server) for details.
