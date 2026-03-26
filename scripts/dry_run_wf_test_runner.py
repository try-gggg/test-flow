"""
Dry-run script for wf_test_runner_v1 workflow.

Uses mock adapters for SkillRouter and Spawner.
Bypasses WorkflowRunner to inject mock Spawner and in-memory StateClient.
"""

import sys
import os
import uuid
import time
from datetime import datetime, timezone
from typing import Any, Optional, List

# ── sys.path setup ────────────────────────────────────────────────────────────
BASE = "/root/.openclaw/workspace/projects/clawtower"
sys.path.insert(0, f"{BASE}/flow-core/src")
sys.path.insert(0, f"{BASE}/skill-router/src")
sys.path.insert(0, f"{BASE}/state-logger/src")
sys.path.insert(0, f"{BASE}/db-crud/src")
sys.path.insert(0, f"{BASE}/unified-state-schema/src")
sys.path.insert(0, f"{BASE}/spawner")

# ── Mock SkillRouter ──────────────────────────────────────────────────────────
from skill_router.base_router import BaseSkillRouter
from skill_router.schema import Skill

class MockSkillRouter(BaseSkillRouter):
    def route(self, labels: List[str], max_results: int = 10) -> List[Skill]:
        return []  # no skills needed for dry run

mock_router = MockSkillRouter()
print("[mock] MockSkillRouter created")

# ── Mock Spawner Adapter (node-aware) ─────────────────────────────────────────
from spawner.models import ExecutionStatus, SpawnResult, SpawnerRequest, StatusResult
from spawner.execution_adapter.base import AbstractAdapter

# Per-node fake outputs keyed by node_id
_NODE_OUTPUTS = {
    "intake": {
        "scenarios": [
            {
                "id": "scenario_001",
                "description": "Test basic workflow intake",
                "inputs": {"test_plan_md": "# Test Plan\n..."},
                "expected_outputs": {"scenarios": [{"id": "scenario_001"}]},
            }
        ]
    },
    "assess": {
        "assessment": (
            "STUB verdict: execution was a stub run. "
            "No real outputs to compare against expected_outputs. Verdict: STUB."
        )
    },
    "report": {
        "report": (
            "# Test Report\n## wf_test_runner_v1 Dry Run\n\n"
            "All nodes executed. run_scenario produced a stub execution. "
            "Assessment: STUB. Workflow structure validated successfully."
        )
    },
}

# Track which node is being spawned based on instruction content
def _infer_node_from_instruction(instruction: str) -> str:
    """Infer the node_id from the instruction template content.

    Use specific phrases that appear in the dispatch_config.instruction_template
    BEFORE variable substitution — these are unique to each node.
    """
    instr_lower = instruction.lower()
    # intake: "you are a test plan parser"
    if "test plan parser" in instr_lower:
        return "intake"
    # report: "generate a full markdown test report"
    if "generate a full markdown test report" in instr_lower:
        return "report"
    # assess: "you are a test assessor"
    if "test assessor" in instr_lower:
        return "assess"
    return "unknown"


class NodeAwareMockAdapter(AbstractAdapter):
    """Mock adapter that returns node-specific outputs based on instruction content."""

    def __init__(self):
        self._store: dict[str, SpawnResult] = {}

    def spawn_agent(self, request: SpawnerRequest) -> SpawnResult:
        execution_id = f"mock-agent-{uuid.uuid4().hex[:8]}"
        now = datetime.now(timezone.utc)
        node_id = _infer_node_from_instruction(request.instruction)
        outputs = _NODE_OUTPUTS.get(node_id, {"result": "mock_output"})
        print(f"  [mock_adapter] spawn_agent -> execution_id={execution_id} node_inferred={node_id!r}")
        result = SpawnResult(
            execution_id=execution_id,
            mode="agent",
            status=ExecutionStatus.COMPLETED,
            summary=f"Mock agent completed for inferred node: {node_id}",
            outputs=outputs,
            error=None,
            started_at=now,
            ended_at=now,
        )
        self._store[execution_id] = result
        return result

    def run_once(self, request: SpawnerRequest) -> SpawnResult:
        execution_id = f"mock-oneshot-{uuid.uuid4().hex[:8]}"
        now = datetime.now(timezone.utc)
        result = SpawnResult(
            execution_id=execution_id,
            mode="oneshot",
            status=ExecutionStatus.COMPLETED,
            summary="Mock oneshot response",
            outputs=None,
            error=None,
            started_at=now,
            ended_at=now,
        )
        self._store[execution_id] = result
        return result

    def get_status(self, execution_id: str) -> StatusResult:
        now = datetime.now(timezone.utc)
        return StatusResult(
            run_id=execution_id,
            status=ExecutionStatus.COMPLETED,
            progress=1.0,
            latest_message="Mock completed",
            started_at=now,
            updated_at=now,
            ended_at=now,
        )

    def get_final_result(self, execution_id: str) -> SpawnResult:
        if execution_id in self._store:
            return self._store[execution_id]
        now = datetime.now(timezone.utc)
        return SpawnResult(
            execution_id=execution_id,
            mode="agent",
            status=ExecutionStatus.COMPLETED,
            summary="Mock result (fallback)",
            outputs={"result": "fallback_mock"},
            error=None,
            started_at=now,
            ended_at=now,
        )

    def close(self):
        pass


mock_adapter = NodeAwareMockAdapter()

# Build a Spawner using our mock adapter
from spawner import Spawner
from spawner.config import SpawnerConfig
mock_spawner = Spawner(config=SpawnerConfig(adapter="mock"), adapter=mock_adapter)
print("[mock] MockSpawner (node-aware) created")

# ── In-memory StateRepo ───────────────────────────────────────────────────────
class InMemoryRepo:
    def __init__(self):
        self._store: dict[str, dict] = {}

    def upsert(self, state_id: str, data: dict) -> None:
        self._store[state_id] = dict(data)

    def get(self, state_id: str) -> Optional[dict]:
        return self._store.get(state_id)

    def list(self, *, workflow_run_id: str, limit: int = 100):
        rows = [v for v in self._store.values() if v.get("workflow_run_id") == workflow_run_id]
        return (len(rows), rows[:limit])

    def commit(self) -> None:
        pass

    def close(self) -> None:
        pass

repo = InMemoryRepo()
from state_logger import StateLogger
state_logger = StateLogger(repo, auto_commit=True)
print("[mock] InMemoryRepo + StateLogger created")

# ── Load & compile workflow ───────────────────────────────────────────────────
from flow_core import WorkflowLoader, WorkflowBuilder

SCHEMA_PATH = f"{BASE}/test-flow/src/wf_test_runner_v1.json"
print(f"\n[compile] Loading schema from: {SCHEMA_PATH}")
schema = WorkflowLoader.load(SCHEMA_PATH)

print("[compile] Building workflow...")
builder = WorkflowBuilder(skill_router=mock_router, spawner_config=None)
# Inject mock spawner directly to bypass lazy construction
builder._spawner = mock_spawner

# run_code_gen=False since run_scenario has no code yet.
# We'll patch the compiled spec after compilation to inject stub code.
print("[compile] Compiling with run_code_gen=False (will patch code node after)...")

# Temporarily patch the validation to allow code=None for dry run
from flow_core import builder as builder_module
_orig_compile = builder_module.WorkflowBuilder.compile.__wrapped__ if hasattr(builder_module.WorkflowBuilder.compile, '__wrapped__') else None

# We need to skip the "code node has no code" check when run_code_gen=False.
# Let's inject stub code directly into the schema before compile.
from flow_core.models import CodeNodeDef

import uuid as _uuid_module

# Pre-generate a UUID string for use in stub code (no import needed inside sandbox)
_STUB_EXEC_ID = str(_uuid_module.uuid4())

# Note: CodeExecutor uses restricted globals — no import allowed.
# We use a hardcoded execution_id (pre-generated above) as a string literal injection.
STUB_CODE = f"""
# Stub execution for run_scenario node (no imports allowed in sandboxed exec)
_scenarios = scenarios if scenarios else []
if _scenarios:
    _scenario = _scenarios[0]
    _exec_record = {{
        "scenario_id": _scenario["id"],
        "execution_id": "{_STUB_EXEC_ID}",
        "state_snapshot": {{
            "stub": True,
            "target_workflow": target_workflow,
            "scenario_inputs": _scenario.get("inputs", {{}}),
        }},
        "status": "stub",
    }}
    executions = [_exec_record]
else:
    executions = []
"""

# Inject stub code into the run_scenario node in the schema
for node in schema.nodes:
    if node.id == "run_scenario" and isinstance(node, CodeNodeDef):
        object.__setattr__(node, 'code', STUB_CODE)
        print(f"[compile] Injected stub code into node 'run_scenario'")

compiled = builder.compile(schema, run_code_gen=False)
print(f"\n[compile] SUCCESS: {compiled.manifest.workflow_id} — {len(compiled.nodes)} nodes")
print(f"[compile] Node registry: {list(compiled.node_registry.keys())}")
print(f"[compile] Build info: built_at={compiled.build_info.built_at}, code_gen_ran={compiled.build_info.code_gen_ran}")
print(f"[compile] Edges: {compiled.build_info.edge_count}")

# ── Inspect compiled node specs ───────────────────────────────────────────────
print("\n[specs] Compiled node specs:")
for spec in compiled.nodes:
    code_preview = (spec.code[:60].replace("\n", "\\n") + "...") if spec.code else "None"
    print(f"  - {spec.node_id} (type={spec.node_type}, code={code_preview!r})")

# ── Custom runner that injects mock state_client ──────────────────────────────
# We bypass WorkflowRunner.run() because it creates its own Spawner internally.
# Instead, we directly build a RunContext with our mocks and invoke the graph.

from flow_core.state_client import StateClient
from flow_core.run_context import RunContext, set_current_run_context
from flow_core.builder import _set_current_run_context

state_client = StateClient(logger_instance=state_logger)
print("\n[runner] StateClient created with InMemory repo")

WORKFLOW_RUN_ID = "dry-run-001"
initial_state = {
    "test_plan_md": (
        "# Test Plan\n\n"
        "## Scenario 1: Basic Intake\n"
        "- Description: Verify the intake node parses the test plan correctly\n"
        "- Inputs: test_plan_md, target_workflow\n"
        "- Expected outputs: scenarios list with one entry"
    ),
    "target_workflow": "wf_test_runner_v1",
    "scenarios": [],
    "executions": [],
    "assessment": "",
    "report": "",
    "errors": [],
}

ctx = RunContext(
    workflow_run_id=WORKFLOW_RUN_ID,
    spawner=mock_spawner,
    state_client=state_client,
    skill_router=mock_router,
)

print(f"[runner] RunContext created: workflow_run_id={WORKFLOW_RUN_ID}")
print("[runner] Invoking compiled graph...\n")

import traceback as _traceback

run_error: Optional[Exception] = None
final_state: dict = {}

try:
    with ctx:
        _set_current_run_context(ctx)
        set_current_run_context(ctx)
        final_state = dict(compiled.graph.invoke(initial_state))
    print("\n[runner] Graph invocation COMPLETE")
except Exception as e:
    run_error = e
    print(f"\n[runner] Graph invocation FAILED: {e}")
    _traceback.print_exc()

# ── Report state from in-memory repo ─────────────────────────────────────────
print("\n" + "=" * 60)
print("NODE STATE TRACE")
print("=" * 60)

# Retrieve all NodeState records for this run
from schema import NodeState
_, raw_rows = repo.list(workflow_run_id=WORKFLOW_RUN_ID)
node_states = []
for row in raw_rows:
    try:
        node_states.append(NodeState.model_validate(row))
    except Exception as e:
        print(f"  [warn] Failed to parse NodeState row: {e}")

# Sort by start_time
node_states.sort(key=lambda s: s.start_time or datetime.min.replace(tzinfo=timezone.utc))

for ns in node_states:
    print(f"\n  Node: {ns.node_name}")
    print(f"    status:     {ns.status}")
    print(f"    start_time: {ns.start_time}")
    print(f"    end_time:   {ns.end_time}")
    if ns.errors:
        for err in ns.errors:
            print(f"    error:      [{err.type}] {err.message}")
    if ns.result and ns.result.output:
        out_keys = list(ns.result.output.keys()) if isinstance(ns.result.output, dict) else "non-dict"
        print(f"    result.output keys: {out_keys}")

print("\n" + "=" * 60)
print("FINAL STATE")
print("=" * 60)
for k, v in final_state.items():
    val_str = str(v)
    if len(val_str) > 200:
        val_str = val_str[:200] + "..."
    print(f"  {k}: {val_str!r}")

# ── Assessment ────────────────────────────────────────────────────────────────
print("\n" + "=" * 60)
print("ASSESSMENT vs EXPECTED")
print("=" * 60)

scenarios_ok = bool(final_state.get("scenarios"))
executions_ok = bool(final_state.get("executions"))
assessment_ok = bool(final_state.get("assessment"))
report_ok = bool(final_state.get("report"))

# Check node state transitions
node_names_logged = [ns.node_name for ns in node_states]
all_nodes_logged = all(n in node_names_logged for n in ["intake", "run_scenario", "assess", "report"])

from schema import NodeStatus
all_success = all(ns.status == NodeStatus.SUCCESS for ns in node_states)

print(f"  intake produced scenarios?   {scenarios_ok} (expected: True)")
print(f"  run_scenario produced execs? {executions_ok} (expected: True)")
print(f"  assess produced assessment?  {assessment_ok} (expected: True)")
print(f"  report produced report?      {report_ok} (expected: True)")
print(f"  all nodes logged?            {all_nodes_logged} (expected: True)")
print(f"  all nodes SUCCESS?           {all_success} (expected: True)")
print(f"  run_error:                   {run_error}")

# ── Write report to Dropbox ───────────────────────────────────────────────────
REPORT_PATH = "/var/lib/syncthing-dropbox/Dropbox/dry-run-wf-test-runner-2026-03-22.md"

# Build execution trace section
exec_trace_lines = []
for ns in node_states:
    exec_trace_lines.append(f"### Node: `{ns.node_name}`")
    exec_trace_lines.append(f"- **Type:** {ns.agent.model if ns.agent else 'unknown'}")
    exec_trace_lines.append(f"- **Status:** {ns.status.value}")
    exec_trace_lines.append(f"- **Start time:** {ns.start_time}")
    exec_trace_lines.append(f"- **End time:** {ns.end_time}")
    if ns.errors:
        for err in ns.errors:
            exec_trace_lines.append(f"- **Error:** [{err.type.value}] {err.message}")
    if ns.result and ns.result.output:
        if isinstance(ns.result.output, dict):
            for k, v in ns.result.output.items():
                v_str = str(v)[:200]
                exec_trace_lines.append(f"- **Output `{k}`:** `{v_str}`")
    exec_trace_lines.append("")

exec_trace = "\n".join(exec_trace_lines)

# Build final state section
final_state_lines = []
for k, v in final_state.items():
    v_str = str(v)[:200]
    final_state_lines.append(f"- **{k}:** `{v_str}`")
final_state_section = "\n".join(final_state_lines)

# Issues
issues = []
if run_error:
    issues.append(f"- Graph invocation raised exception: `{run_error}`")
if not scenarios_ok:
    issues.append("- `intake` node did not produce `scenarios` in final state")
if not executions_ok:
    issues.append("- `run_scenario` node did not produce `executions` in final state")
if not assessment_ok:
    issues.append("- `assess` node did not produce `assessment` in final state")
if not report_ok:
    issues.append("- `report` node did not produce `report` in final state")
if not all_nodes_logged:
    missing = [n for n in ["intake", "run_scenario", "assess", "report"] if n not in node_names_logged]
    issues.append(f"- Missing NodeState records for: {missing}")
if not all_success:
    failed = [ns.node_name for ns in node_states if ns.status != NodeStatus.SUCCESS]
    issues.append(f"- Nodes not in SUCCESS state: {failed}")

issues_section = "\n".join(issues) if issues else "None found."

# Verdict
all_checks = [scenarios_ok, executions_ok, assessment_ok, report_ok, all_nodes_logged, all_success, run_error is None]
pass_count = sum(all_checks)
if pass_count == len(all_checks):
    verdict = "PASS"
    verdict_explanation = "All expected behaviors were observed. Workflow compiled and executed cleanly with mock adapters."
elif pass_count >= len(all_checks) - 2:
    verdict = "PARTIAL"
    verdict_explanation = f"{pass_count}/{len(all_checks)} checks passed. Some deviations observed; see Issues section."
else:
    verdict = "FAIL"
    verdict_explanation = f"Only {pass_count}/{len(all_checks)} checks passed. Major deviations from expected behavior."

# Build info
manifest = compiled.manifest
build_info = compiled.build_info

report_content = f"""# Dry Run Report — wf_test_runner_v1 — 2026-03-22

## Compile Result

- **workflow_id:** `{manifest.workflow_id}`
- **version:** `{manifest.version}`
- **node count:** {build_info.node_count}
- **edge count:** {build_info.edge_count}
- **Node registry keys:** `{list(compiled.node_registry.keys())}`
- **built_at:** `{build_info.built_at}`
- **code_gen_ran:** `{build_info.code_gen_ran}`

## Execution Trace

{exec_trace}

## Final State

{final_state_section}

## Assessment vs Expected Behavior

| Check | Expected | Actual |
|-------|----------|--------|
| intake produced scenarios? | Yes (1 item) | {scenarios_ok} |
| run_scenario produced executions? | Yes (1 stub entry) | {executions_ok} |
| assess produced assessment string? | Yes | {assessment_ok} |
| report produced report string? | Yes | {report_ok} |
| All NodeState transitions logged? | Yes (RUNNING → SUCCESS per node) | {all_nodes_logged and all_success} |

## Issues Found

{issues_section}

## Verdict

**{verdict}** — {verdict_explanation}
"""

os.makedirs(os.path.dirname(REPORT_PATH), exist_ok=True)
with open(REPORT_PATH, "w", encoding="utf-8") as f:
    f.write(report_content)

print(f"\n[report] Written to: {REPORT_PATH}")
print(f"[verdict] {verdict} — {verdict_explanation}")
