"""Pure grading for the tool-selection eval (ADR-004). No I/O, unit-tested."""

from dataclasses import dataclass, field
from typing import Any

PRESENCE_ONLY_ARGS = frozenset({"cursor"})  # opaque values: only check that they were passed


@dataclass(frozen=True)
class EvalCase:
    """One line of tool_selection.jsonl."""

    id: str
    request: str
    expected_tool: str | None
    expected_args_subset: dict[str, Any] = field(default_factory=dict)
    notes: str = ""


@dataclass(frozen=True)
class ToolCall:
    """The first tool_use block the model produced, if any."""

    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Grade:
    """Outcome for one case."""

    case_id: str
    passed: bool
    expected_tool: str | None
    actual_tool: str | None
    reason: str


def grade_case(case: EvalCase, call: ToolCall | None) -> Grade:
    """Exact tool match AND every expected argument present and equal (ADR-004)."""
    actual = call.name if call else None
    if case.expected_tool is None:
        ok = call is None
        return Grade(case.id, ok, None, actual, "no tool call" if ok else f"called {actual}")
    if call is None:
        return Grade(case.id, False, case.expected_tool, None, "no tool call")
    if call.name != case.expected_tool:
        return Grade(case.id, False, case.expected_tool, actual, f"wrong tool: {actual}")
    for key, expected in case.expected_args_subset.items():
        if key not in call.arguments:
            return Grade(case.id, False, case.expected_tool, actual, f"missing arg: {key}")
        if key in PRESENCE_ONLY_ARGS:
            continue
        if call.arguments[key] != expected:
            return Grade(
                case.id,
                False,
                case.expected_tool,
                actual,
                f"arg {key}={call.arguments[key]!r}, expected {expected!r}",
            )
    return Grade(case.id, True, case.expected_tool, actual, "ok")


def accuracy(grades: list[Grade]) -> float:
    """Fraction passed; 0.0 for an empty list."""
    return sum(g.passed for g in grades) / len(grades) if grades else 0.0


def gate(current: float, baseline: float, max_drop: float) -> bool:
    """True when ``current`` is within ``max_drop`` of ``baseline``."""
    return current >= baseline - max_drop


def markdown_table(grades: list[Grade]) -> str:
    """Per-case table plus the aggregate line."""
    lines = [
        "| id | expected | actual | pass | reason |",
        "|---|---|---|---|---|",
        *(
            f"| {g.case_id} | {g.expected_tool} | {g.actual_tool} | "
            f"{'yes' if g.passed else 'no'} | {g.reason} |"
            for g in grades
        ),
        "",
        f"**Accuracy: {accuracy(grades):.1%} ({sum(g.passed for g in grades)}/{len(grades)})**",
    ]
    return "\n".join(lines)
