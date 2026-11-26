## What

<!-- One paragraph. Link the ADR if this changes a decision. -->

## Why

## Checklist

- [ ] Conventional Commit title (`feat(tools): ...`, `fix(oauth): ...`, `docs(adr): ...`)
- [ ] `make lint` and `make test` pass locally
- [ ] Integration tests pass or are untouched (`make test-integration`)
- [ ] New/changed behaviour has a unit test in `tests/unit` (pure, no mocks)
- [ ] **Tool names, descriptions or schemas changed → eval re-run (`make eval`) and `tests/evals/baseline.json` updated deliberately**, with the score delta noted below
- [ ] New `Settings` field → added to `.env.example`, `infra/fly/fly.toml` `[env]` (if non-secret) and `infra/docker/compose.yml`
- [ ] Architecture rule change → ADR added/updated in `docs/adr/`
- [ ] No secrets in the diff

## Eval delta (if tool surface changed)

<!-- before → after, e.g. 0.93 → 0.97. Paste the aggregate row from eval-results. -->
