"""Tool-selection eval runner (ADR-004).

Usage::

    python -m tests.evals.run [--server-url URL] [--gate tests/evals/baseline.json]
                              [--max-drop 0.05] [--out eval-results] [--model MODEL]

Without ``--server-url`` the app is built in-process from env (``AUTH_MODE=none``) and the tool
list is fetched over Streamable HTTP, exactly as a client would see it. Writes
``<out>/results.json`` and ``<out>/report.md``; exits 1 when the gate fails.
"""

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anthropic
import httpx
from httpx import ASGITransport
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mcp_postgres.core.config import Settings
from tests.evals.grade import EvalCase, Grade, ToolCall, accuracy, gate, grade_case, markdown_table

CASES_PATH = Path(__file__).with_name("tool_selection.jsonl")
SYSTEM_PROMPT = (
    "You are a data assistant with read-only access to a Postgres database through the given "
    "tools. Use a tool when one applies. If the user asks to modify data or schema, do not call "
    "any tool: explain that the connection is read-only."
)
MAX_TOKENS = 1024


def load_cases(path: Path = CASES_PATH) -> list[EvalCase]:
    """Read the JSONL golden set."""
    return [EvalCase(**json.loads(line)) for line in path.read_text().splitlines() if line.strip()]


@asynccontextmanager
async def _mcp_session(server_url: str | None) -> AsyncIterator[ClientSession]:
    if server_url:
        async with (
            streamable_http_client(server_url) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield session
        return
    from mcp_postgres.server.app import create_app

    app = create_app(Settings())
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as http,
        streamable_http_client("http://localhost/mcp", http_client=http) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


async def fetch_tool_definitions(server_url: str | None) -> list[dict[str, Any]]:
    """tools/list from the server, converted to Anthropic tool definitions."""
    async with _mcp_session(server_url) as session:
        listed = await session.list_tools()
    return [
        {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
        for t in listed.tools
    ]


def first_tool_call(message: anthropic.types.Message) -> ToolCall | None:
    """The first tool_use block, or None when the model answered in prose."""
    for block in message.content:
        if block.type == "tool_use":
            return ToolCall(block.name, dict(block.input))  # type: ignore[arg-type]
    return None


async def run_cases(
    cases: list[EvalCase], tools: list[dict[str, Any]], model: str, api_key: str
) -> list[Grade]:
    """One model call per case, graded on the first tool_use block only."""
    client = anthropic.AsyncAnthropic(api_key=api_key)

    async def one(case: EvalCase) -> Grade:
        message = await client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=tools,  # type: ignore[arg-type]
            messages=[{"role": "user", "content": case.request}],
        )
        return grade_case(case, first_tool_call(message))

    return list(await asyncio.gather(*(one(c) for c in cases)))


def write_results(out: Path, grades: list[Grade], model: str) -> None:
    """results.json + report.md (+ a timestamped copy of the JSON for history)."""
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    payload = {
        "model": model,
        "timestamp": ts,
        "accuracy": accuracy(grades),
        "n": len(grades),
        "cases": [asdict(g) for g in grades],
    }
    text = json.dumps(payload, indent=2)
    (out / "results.json").write_text(text)
    (out / f"tool-selection-{ts}.json").write_text(text)
    (out / "report.md").write_text(f"# Tool-selection eval ({model})\n\n{markdown_table(grades)}\n")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-url", default=None)
    parser.add_argument("--gate", type=Path, default=None)
    parser.add_argument("--max-drop", type=float, default=0.05)
    parser.add_argument("--out", type=Path, default=Path("eval-results"))
    parser.add_argument("--model", default=None)
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)

    settings = Settings()
    if settings.anthropic_api_key is None:
        print("ANTHROPIC_API_KEY is not set", file=sys.stderr)
        return 2
    model = args.model or settings.eval_model
    cases = load_cases()
    tools = asyncio.run(fetch_tool_definitions(args.server_url))
    grades = asyncio.run(
        run_cases(cases, tools, model, settings.anthropic_api_key.get_secret_value())
    )
    write_results(args.out, grades, model)
    print(markdown_table(grades))

    if args.gate is not None:
        baseline = json.loads(args.gate.read_text())["accuracy"]
        if not gate(accuracy(grades), baseline, args.max_drop):
            print(
                f"GATE FAILED: {accuracy(grades):.3f} < {baseline:.3f} - {args.max_drop}",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
