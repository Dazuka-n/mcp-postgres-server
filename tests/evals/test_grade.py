from tests.evals.grade import EvalCase, ToolCall, accuracy, gate, grade_case, markdown_table


def case(expected_tool: str | None = "query", **args: object) -> EvalCase:
    return EvalCase(id="c", request="r", expected_tool=expected_tool, expected_args_subset=args)


def test_exact_tool_and_args_pass() -> None:
    g = grade_case(case(table="orders"), ToolCall("query", {"table": "orders", "schema": "public"}))
    assert g.passed


def test_wrong_tool_fails() -> None:
    assert not grade_case(case(), ToolCall("explain", {})).passed


def test_missing_arg_fails() -> None:
    g = grade_case(case(table="orders"), ToolCall("query", {}))
    assert not g.passed and "missing" in g.reason


def test_wrong_arg_value_fails() -> None:
    assert not grade_case(case(table="orders"), ToolCall("query", {"table": "x"})).passed


def test_cursor_compared_by_presence_only() -> None:
    g = grade_case(case(cursor="<any>"), ToolCall("query", {"cursor": "abc123"}))
    assert g.passed


def test_negative_case_passes_when_no_call() -> None:
    assert grade_case(case(expected_tool=None), None).passed
    assert not grade_case(case(expected_tool=None), ToolCall("query", {})).passed


def test_no_call_on_positive_case_fails() -> None:
    assert not grade_case(case(), None).passed


def test_accuracy_and_gate() -> None:
    grades = [grade_case(case(), ToolCall("query", {})), grade_case(case(), None)]
    assert accuracy(grades) == 0.5
    assert accuracy([]) == 0.0
    assert gate(0.86, 0.9, 0.05)
    assert not gate(0.84, 0.9, 0.05)


def test_markdown_table_has_rows_and_total() -> None:
    table = markdown_table([grade_case(case(), ToolCall("query", {}))])
    assert "| c | query | query | yes | ok |" in table
    assert "Accuracy: 100.0%" in table
