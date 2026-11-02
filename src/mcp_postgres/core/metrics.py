"""Prometheus metrics, exposed at /metrics."""

from prometheus_client import Counter, Histogram

TOOL_CALLS = Counter("mcp_tool_calls_total", "Tool calls by outcome", ["tool", "status"])
TOOL_LATENCY = Histogram("mcp_tool_latency_seconds", "Tool call latency", ["tool"])
AUTH_FAILURES = Counter("mcp_auth_failures_total", "Rejected bearer tokens", ["reason"])

STATUS_OK = "ok"
STATUS_ERROR = "error"
