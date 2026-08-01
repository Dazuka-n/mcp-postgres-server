# Portfolio-standard targets. All Python runs through uv.
.DEFAULT_GOAL := help
COMPOSE       := docker compose -f infra/docker/compose.yml
# Superuser DSN of the compose Postgres; override for another local DB.
SEED_DB_URL   ?= postgresql://postgres:postgres@localhost:5432/demo
MCP_URL       ?= http://localhost:8000/mcp

.PHONY: help dev test test-integration eval eval-gate lint fmt seed inspect deploy

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-18s %s\n", $$1, $$2}'

dev: ## Postgres (seeded) + server with AUTH_MODE=none on :8000
	$(COMPOSE) up --build

test: ## Unit tests
	uv run pytest tests/unit

test-integration: ## Integration tests (needs Docker)
	uv run pytest tests/integration -m integration

eval: ## Tool-selection eval (needs ANTHROPIC_API_KEY)
	uv run python -m tests.evals.run

eval-gate: ## Eval, failing on >5% drop vs baseline
	uv run python -m tests.evals.run --gate tests/evals/baseline.json --max-drop 0.05

lint: ## ruff check + format check + mypy --strict
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

fmt: ## Auto-fix lint and format
	uv run ruff check --fix .
	uv run ruff format .

seed: ## Load the demo schema into the local DB (SEED_DB_URL)
	psql "$(SEED_DB_URL)" -v ON_ERROR_STOP=1 -f scripts/seed_demo_db.sql

inspect: ## MCP Inspector against the local server
	npx @modelcontextprotocol/inspector --transport http --server-url $(MCP_URL)

deploy: ## flyctl deploy (run from repo root)
	flyctl deploy --config infra/fly/fly.toml --dockerfile infra/docker/Dockerfile .
