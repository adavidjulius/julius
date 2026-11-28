"""Event-driven stateful workflow engine with declarative routing and condition branching.

Adapted from CrewAI architectural patterns for Julius with zero external telemetry,
zero LangChain/CrewAI dependencies, and pure Python 3.12+ standard library.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable, Generic, TypeVar, cast

T = TypeVar("T")


class FlowCondition:
    """Base condition interface for triggering flow methods."""

    def is_satisfied(self, completed_events: set[str]) -> bool:
        """Determines if the condition is satisfied given the set of completed events."""
        raise NotImplementedError


class TriggerCondition(FlowCondition):
    """Trigger condition matching a single event name or method."""

    def __init__(self, trigger: str | Callable[..., Any]):
        if callable(trigger) and hasattr(trigger, "__name__"):
            self.trigger_name = trigger.__name__
        else:
            self.trigger_name = str(trigger)

    def is_satisfied(self, completed_events: set[str]) -> bool:
        return self.trigger_name in completed_events

    def __repr__(self) -> str:
        return f"TriggerCondition({self.trigger_name!r})"


class OrCondition(FlowCondition):
    """Logical OR condition: satisfied if ANY of the child conditions are met."""

    def __init__(self, *conditions: Any):
        self.conditions = [_to_condition(c) for c in conditions]

    def is_satisfied(self, completed_events: set[str]) -> bool:
        return any(c.is_satisfied(completed_events) for c in self.conditions)

    def __repr__(self) -> str:
        return f"or_({', '.join(repr(c) for c in self.conditions)})"


class AndCondition(FlowCondition):
    """Logical AND condition: satisfied only if ALL of the child conditions are met."""

    def __init__(self, *conditions: Any):
        self.conditions = [_to_condition(c) for c in conditions]

    def is_satisfied(self, completed_events: set[str]) -> bool:
        return all(c.is_satisfied(completed_events) for c in self.conditions)

    def __repr__(self) -> str:
        return f"and_({', '.join(repr(c) for c in self.conditions)})"


def or_(*triggers: Any) -> OrCondition:
    """Combines multiple triggers with logical OR."""
    return OrCondition(*triggers)


def and_(*triggers: Any) -> AndCondition:
    """Combines multiple triggers with logical AND."""
    return AndCondition(*triggers)


def _to_condition(cond: Any) -> FlowCondition:
    if isinstance(cond, FlowCondition):
        return cond
    return TriggerCondition(cond)


def start(condition: Any = None) -> Any:
    """Decorator marking a method as an entrypoint for the Flow.

    Can be used as:
        @start
        def my_entry(self): ...

        @start()
        def my_entry(self): ...

        @start(condition=or_("init_a", "init_b"))
        def my_entry(self): ...
    """
    def decorator(fn: Any) -> Any:
        fn.__flow_start__ = True
        if condition is not None:
            fn.__flow_condition__ = _to_condition(condition)
        elif not hasattr(fn, "__flow_condition__"):
            fn.__flow_condition__ = None
        return fn

    if callable(condition) and not isinstance(condition, FlowCondition) and not hasattr(condition, "__flow_start__"):
        fn = condition
        fn.__flow_start__ = True
        if not hasattr(fn, "__flow_condition__"):
            fn.__flow_condition__ = None
        return fn

    return decorator


def listen(*conditions: Any) -> Any:
    """Decorator marking a method to listen for event(s), route token(s), or conditions.

    Can be used as:
        @listen("step_a")
        def step_b(self): ...

        @listen(step_a)
        def step_b(self): ...

        @listen("ROUTE_1", "ROUTE_2")  # OR semantics
        def handle_routes(self): ...

        @listen(or_("A", "B"))
        def handle_or(self): ...

        @listen(and_("A", "B"))
        def handle_and(self): ...
    """
    if len(conditions) == 1:
        cond = conditions[0]
        if isinstance(cond, (list, tuple)):
            resolved_cond = or_(*cond)
        else:
            resolved_cond = _to_condition(cond)
    elif len(conditions) > 1:
        resolved_cond = or_(*conditions)
    else:
        raise ValueError("@listen requires at least one trigger condition")

    def decorator(fn: Any) -> Any:
        fn.__flow_listen__ = True
        fn.__flow_condition__ = resolved_cond
        return fn

    return decorator


def router(condition: Any = None) -> Any:
    """Decorator marking a method as a dynamic router that returns branching route token(s).

    Can be used as:
        @router
        def branch(self): return "PATH_A"

        @router()
        def branch(self): return "PATH_A"

        @router(condition="step_a")
        def branch(self): return "PATH_A"
    """
    def decorator(fn: Any) -> Any:
        fn.__flow_router__ = True
        if condition is not None:
            fn.__flow_condition__ = _to_condition(condition)
        return fn

    if callable(condition) and not isinstance(condition, FlowCondition):
        fn = condition
        fn.__flow_router__ = True
        return fn

    return decorator


class Flow(Generic[T]):
    """Generic event-driven stateful workflow engine.

    Attributes:
        state: The flow's persistent state object of generic type T.
    """

    state: T

    def __init__(
        self,
        initial_state: T | None = None,
        event_emitter: Callable[[str, dict[str, Any]], Any] | None = None,
    ) -> None:
        """Initializes the Flow with an optional initial state and event callback."""
        if initial_state is not None:
            self.state = initial_state
        else:
            self.state = cast(T, {})
        self._event_emitter = event_emitter

    def emit(self, event_kind: str, data: dict[str, Any] | None = None) -> None:
        """Emits a lifecycle event to an external subscriber (e.g. TUI IPC)."""
        if self._event_emitter:
            try:
                self._event_emitter(event_kind, data or {})
            except Exception:
                pass

    async def kickoff(self, inputs: dict[str, Any] | None = None) -> Any:
        """Executes the workflow graph until all triggered methods complete.

        Args:
            inputs: Optional dictionary of inputs merged into state or passed to start steps.

        Returns:
            The return value of the final completed method, or self.state if steps return None.
        """
        if inputs:
            if isinstance(self.state, dict):
                self.state.update(inputs)
            elif hasattr(self.state, "__dict__"):
                for k, v in inputs.items():
                    try:
                        setattr(self.state, k, v)
                    except Exception:
                        pass

        # Introspect methods decorated with @start, @listen, or @router
        flow_methods: dict[str, Any] = {}
        for name in dir(self):
            if name.startswith("__"):
                continue
            try:
                attr = getattr(self, name)
            except Exception:
                continue
            if callable(attr):
                is_start = getattr(attr, "__flow_start__", False)
                is_listen = getattr(attr, "__flow_listen__", False)
                is_router = getattr(attr, "__flow_router__", False)
                if is_start or is_listen or is_router:
                    flow_methods[name] = attr

        completed_events: set[str] = set()
        executed_methods: set[str] = set()
        last_result: Any = None

        self.emit("flow_started", {"flow_name": self.__class__.__name__})

        while True:
            ready_methods: list[tuple[str, Any]] = []

            for name, method in flow_methods.items():
                if name in executed_methods:
                    continue

                is_start = getattr(method, "__flow_start__", False)
                condition: FlowCondition | None = getattr(method, "__flow_condition__", None)

                if is_start and condition is None:
                    # Initial unconditional start step
                    ready_methods.append((name, method))
                elif condition is not None and condition.is_satisfied(completed_events):
                    ready_methods.append((name, method))

            if not ready_methods:
                break

            for name, method in ready_methods:
                self.emit("flow_step", {"step_name": name, "status": "started"})

                try:
                    sig = inspect.signature(method)
                    param_count = len(sig.parameters)
                except (ValueError, TypeError):
                    param_count = 0

                if param_count == 0:
                    res = method()
                elif param_count == 1:
                    res = method(inputs if inputs is not None else last_result)
                else:
                    res = method()

                if inspect.iscoroutine(res):
                    res = await res

                executed_methods.add(name)
                completed_events.add(name)
                last_result = res

                self.emit("flow_step", {"step_name": name, "status": "completed", "result": res})

                # Process router return value
                if getattr(method, "__flow_router__", False):
                    if isinstance(res, str):
                        completed_events.add(res)
                        self.emit("flow_routed", {"router_name": name, "route": res})
                    elif isinstance(res, (list, tuple, set)):
                        for token in res:
                            if isinstance(token, str):
                                completed_events.add(token)
                                self.emit("flow_routed", {"router_name": name, "route": token})

        final_output = last_result if last_result is not None else self.state
        self.emit("flow_completed", {"result": final_output})
        return final_output
