"""A stand-in for a headless coding agent in the research workflow tests.

It reads the step's prompt on standard input, answers the step from the data in
it, and, for implement, commits a change in the current directory. It writes a
line per step to the file named by FAKE_AGENT_LOG, if set.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

prompt = sys.stdin.read()
title = re.search(r"^## (.+)$", prompt, re.MULTILINE).group(1).strip()
data = json.loads(
    re.search(r"# Data\n\n```json\n(.*?)\n```", prompt, re.DOTALL).group(1)
)
if os.environ.get("FAKE_AGENT_LOG"):
    with open(os.environ["FAKE_AGENT_LOG"], "a") as log:
        guided = "guided" if "Guidance from the person" in prompt else ""
        log.write(f"{title}\t{os.getcwd()}\t{guided}\n")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def first_value() -> dict:
    run = data["runs"][0]
    metric = data["metrics"][0]["name"]
    return {"run_id": run["run_id"], "metric": metric, "value": run["metrics"][metric]}


if title == "Design":
    count = int(os.environ.get("FAKE_AGENT_DESIGNS", "1"))
    reply = {
        "experiments": [
            {
                "record_id": "baseline" if index == 1 else f"variant-{index}",
                "summary": "Baseline" if index == 1 else f"Variant {index}",
                "hypothesis": "Loss falls",
                "expected": "Lower loss",
                "change": "Train a model",
            }
            for index in range(1, count + 1)
        ]
    }
elif title == "Review design":
    reply = {
        "verdicts": [
            {"record_id": item["record_id"], "decision": "approve", "findings": []}
            for item in data["experiments"]
        ],
        "sources": ["model knowledge"],
    }
elif title == "Implement":
    if os.environ.get("FAKE_AGENT_NO_COMMIT"):
        Path("train.py").write_text("print('uncommitted')\n")
        reply = {"commit": git("rev-parse", "HEAD")}
    else:
        Path("train.py").write_text("print('loss 0.5')\n")
        git("add", "train.py")
        git("commit", "-q", "-m", "Implement the experiment")
        reply = {
            "commit": git("rev-parse", "HEAD"),
            "smoke_command": "python train.py",
            "smoke_output": "loss 0.5",
        }
elif title == "Analyze":
    run = data["runs"][0]
    reply = {"verdict": "supports", "conclusion": f"{run['run_id']} supports it."}
elif title == "Review result":
    reply = {
        "own_verdict": "supports",
        "decision": "approve",
        "findings": [],
        "sources": ["model knowledge"],
        "evidence": [first_value()],
    }
elif title == "Triage":
    reply = {"decision": "stop", "reason": "The question is answered."}
elif title == "Summarize":
    reply = {"report": "The baseline supports the hypothesis."}
elif title == "Acceptance review":
    metric = data["metrics"][0]["name"]
    reply = {
        "outcome": "accept",
        "sources": ["model knowledge"],
        "evidence": [
            {"run_id": run["run_id"], "metric": metric, "value": run["metrics"][metric]}
            for evidence in data["evidence"].values()
            for run in evidence["runs"][:1]
        ],
    }
else:
    raise SystemExit(f"Unexpected step: {title}")
print("Done.\n" + json.dumps(reply))
