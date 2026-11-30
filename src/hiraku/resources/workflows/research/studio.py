"""The research graph for LangGraph's development server and Studio.

`langgraph dev` loads a module-level `graph` and checkpoints it in its own store,
so a study started there is separate from `hiraku workflow` sessions. Use it to
watch and debug the graph; run studies with `hiraku workflow start`. Point a
`langgraph.json` at the project root to this file:

    {
      "dependencies": ["."],
      "graphs": {"research": "./hiraku/workflows/research/studio.py:graph"}
    }
"""

from __future__ import annotations

import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from hiraku.project import Project

_PATH = Path(__file__).with_name("workflow.py")
_SPEC = spec_from_file_location("hiraku_research_workflow", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = module_from_spec(_SPEC)
# LangGraph resolves the state's type hints through the module's globals.
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)

graph = _MODULE.build_graph(None, project=Project.discover(_PATH.parent))
