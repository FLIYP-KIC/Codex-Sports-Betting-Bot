# Repository operating rules

These rules apply to every human, agent, and automation working in this repository.

## Delivery

- Put every tracked change on a feature branch and deliver it through a GitHub pull
  request. Never commit or push directly to `main`.
- Use the `codex/` branch prefix for new agent work unless an existing stack has a
  different established prefix.
- Keep a pull request focused. For stacked pull requests, document the base branch
  and merge order, then retarget each child to `main` after its parent merges.
- Stage explicit paths. Do not stage generated `reports/`, local `data/`, secrets,
  model binaries, or unrelated user changes.
- A change is not delivered until its branch is pushed and its pull request exists.
  Record the PR URL in the task handoff and automation memory.

See `docs/engineering-workflow.md` for the full workflow.

## Safety and data use

- The decision layer may independently return `BET` or `PASS` for a model-supported
  market. A `BET` decision may specify the market, side, executable limit price,
  expiration, and a policy-capped recommended stake or exposure only after the
  applicable model and prospective-evidence gates pass. Until then it must return
  `PASS` or a zero-stake shadow recommendation.
- A `BET` decision is decision support, not order authority. Never transmit, fund,
  modify, or cancel a real wager; add an authenticated wager-placement path; or
  collect custody credentials. The user must review and submit any real order in
  the venue, and the project may then record the user-reported fill for tracking.
- Do not spend Odds API credits for tests, audits, builds, or health checks. A live
  odds request requires an explicit operational need and must be reported with its
  quota usage.
- Never commit `.env`, credentials, provider payloads, licensed raw data, or local
  database contents. Redact credentials and query parameters from errors and logs.
- Keep Postgres, the worker, the dashboard, and crawlers bound to loopback unless an
  authenticated deployment design has been reviewed.
- SportsDataIO free-trial values remain quarantined and non-production.

## Required checks

- Python: `uv sync --frozen --extra dev`, `uv run ruff check .`, and
  `uv run pytest -q`.
- Dashboard: `pnpm install --frozen-lockfile`, `pnpm typecheck`, and
  `pnpm dashboard:build`.
- Supply chain: `pnpm audit --prod` and the locked `pip-audit` command used in CI.
- Docker changes: render the Compose configuration and verify loopback bindings,
  health checks, least privilege, and migration idempotency.
- Do not promote a model because of ROI alone. Require leakage-safe chronological
  evaluation, calibration and subgroup gates, artifact provenance, and prospective
  evidence defined by the model policy.
