"""Task specification, execution output, and dependency context aggregation.

Adapted from CrewAI architectural patterns for Julius with zero external telemetry
and pure Python 3.12+ standard library.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from src.coordinator.role_agent import RoleAgent


TASK_CONTEXT_DIVIDER = "\n\n----------\n\n"


@dataclass
class TaskOutput:
    """Encapsulates the execution result of a task.

    Attributes:
        raw: Raw textual output produced by the agent.
        json_dict: Optional parsed JSON dictionary if structured output was requested.
        status: Execution status ('completed', 'failed', etc.).
    """

    raw: str
    json_dict: dict[str, Any] | None = None
    status: str = "completed"


@dataclass
class TaskSpec:
    """Definition of a discrete unit of work within a workflow.

    Attributes:
        name: Short descriptive identifier for the task.
        description: Detailed instructions and requirements for what needs to be done.
        expected_output: Clear specification of the expected deliverables.
        agent: Optional RoleAgent persona assigned to execute this task.
        context: Upstream TaskSpec dependencies whose outputs provide context.
        output: Execution result once the task has been completed.
    """

    name: str
    description: str
    expected_output: str
    agent: RoleAgent | None = None
    context: list[TaskSpec] = field(default_factory=list)
    output: TaskOutput | None = None

    def __repr__(self) -> str:
        agent_role = self.agent.role if self.agent else None
        context_names = [t.name for t in self.context]
        return (
            f"TaskSpec(name={self.name!r}, agent={agent_role!r}, "
            f"context={context_names!r}, has_output={self.output is not None})"
        )


def validate_task_dag(tasks: list[TaskSpec]) -> None:
    """Validates the task dependency graph for sequential execution.

    Ensures that:
    1. There are no circular dependencies (e.g. A -> B -> A).
    2. There are no self-dependencies (A -> A).
    3. There are no forward-dependency violations (a task depending on a task that
       appears later in the sequence).
    4. All referenced context tasks exist in the task list.

    Args:
        tasks: Sequentially ordered list of TaskSpec instances.

    Raises:
        ValueError: If a circular dependency, forward dependency, or missing task is detected.
    """
    if not tasks:
        return

    task_map: dict[int, TaskSpec] = {id(t): t for t in tasks}
    task_indices: dict[int, int] = {id(t): idx for idx, t in enumerate(tasks)}

    # 1. Check for cycles using DFS across all tasks
    VISITING = 1
    VISITED = 2
    state: dict[int, int] = {}
    path: list[TaskSpec] = []

    def dfs(current: TaskSpec) -> None:
        cid = id(current)
        state[cid] = VISITING
        path.append(current)

        for dep in current.context:
            did = id(dep)
            if state.get(did) == VISITING:
                cycle_names = [t.name for t in path] + [dep.name]
                raise ValueError(
                    f"Circular dependency detected in task DAG: {' -> '.join(cycle_names)}"
                )
            if did not in state:
                dfs(dep)

        path.pop()
        state[cid] = VISITED

    for t in tasks:
        if id(t) not in state:
            dfs(t)

    # 2. Check for forward-dependency violations in sequential ordering
    for idx, task in enumerate(tasks):
        for dep in task.context:
            did = id(dep)
            if did not in task_indices:
                raise ValueError(
                    f"Task '{task.name}' references dependency '{dep.name}' which is not in the task sequence."
                )
            dep_idx = task_indices[did]
            if dep_idx > idx:
                raise ValueError(
                    f"Forward-dependency violation: Task '{task.name}' (index {idx}) depends on "
                    f"task '{dep.name}' (index {dep_idx}) which appears later in sequence."
                )
            if dep_idx == idx:
                raise ValueError(
                    f"Circular dependency detected: Task '{task.name}' depends on itself."
                )


def aggregate_task_context(dependencies: list[TaskSpec]) -> str:
    """Combines outputs of upstream task dependencies with clear markdown dividers.

    Args:
        dependencies: List of completed upstream TaskSpec instances.

    Returns:
        Formatted context string separated by '\\n\\n----------\\n\\n',
        or an empty string if dependencies or outputs are empty.
    """
    if not dependencies:
        return ""

    raw_outputs: list[str] = []
    for dep in dependencies:
        if dep is not None and dep.output is not None:
            raw = dep.output.raw
            if raw and raw.strip():
                raw_outputs.append(raw.strip())

    return TASK_CONTEXT_DIVIDER.join(raw_outputs)
