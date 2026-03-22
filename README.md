# test-flow

Workflow definitions for testing and validating ClawTower workflows. Part of the [ClawTower](../README.md) project.

---

## Purpose

`test-flow` provides reusable workflow definitions that can run structured test plans against other ClawTower workflows. Instead of hand-writing test scripts, you define a Markdown test plan and let the workflow handle parsing, execution (or stub simulation), assessment, and report generation.

---

## `wf_test_runner_v1` — 4-Node Test Pipeline

The primary workflow in this repo. Given a Markdown test plan and a target workflow id, it runs a structured test cycle:

```
intake → run_scenario → assess → report → __end__
```

### Node Table

| id             | type  | description                                                                 |
|----------------|-------|-----------------------------------------------------------------------------|
| `intake`       | agent | Parse the test plan Markdown; extract exactly one scenario into state.      |
| `run_scenario` | code  | Produce a stub execution record (no live runner call); append to state.     |
| `assess`       | agent | Compare stub execution against expected outputs; produce a verdict.         |
| `report`       | agent | Generate a complete Markdown test report from the assessment and test plan. |

### State Channel Table

| channel          | type | reducer | description                                              |
|------------------|------|---------|----------------------------------------------------------|
| `test_plan_md`   | str  | replace | Raw Markdown test plan (workflow input)                  |
| `target_workflow`| str  | replace | Id of the workflow under test (e.g. `wf_my_feature_v1`) |
| `scenarios`      | list | append  | Parsed scenario objects — restricted to exactly one item |
| `executions`     | list | append  | Execution records (stub or live)                         |
| `assessment`     | str  | replace | Structured assessment string from the assess node        |
| `report`         | str  | replace | Final Markdown test report                               |
| `errors`         | list | append  | Error strings accumulated by any node                    |

---

## Loading and Compiling with flow-core

```python
import sys
sys.path.insert(0, '/path/to/clawtower/flow-core/src')

from flow_core.loader import WorkflowLoader
from flow_core.builder import WorkflowBuilder

# Load the schema
schema = WorkflowLoader.load('src/wf_test_runner_v1.json')
print(f'Loaded: {schema.id} v{schema.version}')
print(f'Nodes: {len(schema.nodes)}, Edges: {len(schema.edges)}')

# Compile into a runnable workflow
compiled = WorkflowBuilder.build(schema)

# Provide initial state
initial_state = {
    'test_plan_md': '# My Test Plan\n\n## Scenario 1\n...',
    'target_workflow': 'wf_my_feature_v1',
}

# Run (uses the compiled graph)
# result = WorkflowRunner(compiled).run(initial_state)
```

---

## Design Decisions

### Single Scenario Per Run

The `intake` node is explicitly restricted to extract **exactly one scenario** from the test plan — always the first (primary) scenario. This keeps `run_scenario` simple and deterministic. Multi-scenario support requires either multiple sequential runs or concurrent node support in flow-core (see Parallelism note below).

### Stub Invocation

`run_scenario` is a **stub node** — it does not call `WorkflowRunner.run()`. Instead it writes a simulated execution record to `state.executions`:

```python
{
    "scenario_id":     scenarios[0]["id"],
    "execution_id":    str(uuid.uuid4()),
    "state_snapshot":  {
        "stub": True,
        "target_workflow": target_workflow,
        "scenario_inputs": scenarios[0].get("inputs", {}),
    },
    "status": "stub",
}
```

This decouples workflow **structure testing** (state routing, node sequencing, report generation) from live runner availability. The `assess` node always receives `status: "stub"` and must return verdict `STUB`.

To enable live invocation in a future version, replace the stub body with a real `WorkflowRunner.run(inputs)` call and update the version to `1.1.0`.

### Parallelism Note

`run_scenario` is currently **sequential** — one node, one scenario. When flow-core gains concurrent node support, it can be replaced by a fan-out pattern: one `run_scenario` branch per scenario in `state.scenarios`. The current single-node design is forward-compatible with that change; no schema restructuring is required.

### Skill Labels

All three `agent` nodes (`intake`, `assess`, `report`) carry skill labels:

```json
"labels": ["test", "workflow-analysis"]
```

This ensures they are dispatched only to agents that declare both `test` and `workflow-analysis` capabilities, preventing accidental dispatch to general-purpose or domain-specific agents.

---

## Structure

```
.
├── src/
│   ├── __init__.py
│   ├── wf_test_runner_v1.json            # Workflow schema (pure JSON, flow-core valid)
│   └── wf_test_runner_v1_annotated.jsonc # Same schema with inline explanatory comments
├── tests/
├── requirements.txt
└── README.md
```

---

## Setup

```bash
pip install -r requirements.txt
```
