# Engineering and GitHub workflow

## PR-only delivery contract

All repository work is branch-and-PR only. `main` is a release branch, not a work
branch. An agent must start from the intended base, create or reuse a feature branch,
run the checks appropriate to the change, push that branch, and open a GitHub pull
request. Local edits without a pushed PR are unfinished work.

The current run-line work is intentionally stacked because each layer depends on the
one before it. Merge the provider/runtime PR first, then retarget and merge identity,
offline model, live shadow pricing, dashboard guardrails, and security hardening in
that order. Never squash or reorder a child before its base is available on `main`.

Every PR description should include:

- scope and explicit non-goals;
- base branch and merge dependency, when stacked;
- tests and builds actually run;
- external APIs contacted and quota consumed;
- migrations, rollback considerations, and residual risks;
- generated-artifact hashes or a provenance manifest when model behavior changes.

## Secrets and generated files

Only `.env.example` belongs in Git. `.env` and all `.env.*` variants are ignored.
Credentials must be random, unique, stored outside Git, and rotated after any
suspected exposure. Never paste a credential into a PR, command output, test fixture,
log, URL, or exception.

Raw provider responses, licensed historical data, DuckDB/Postgres contents, reports,
prediction CSVs, and serialized Python models remain outside Git. Commit a sanitized
manifest with hashes, source commit, data window, evaluation metrics, operating mode,
and reproduction command. Treat `joblib` artifacts as executable input: load only a
trusted artifact whose digest and provenance have been verified.

## Validation and API discipline

The pull-request workflow runs Python tests and linting, dashboard typechecking and
build, dependency audits, and secret scanning. Dependency updates are proposed by
Dependabot as PRs rather than written directly to `main`.

Audits and CI must not call The Odds API or any sports provider. Unit tests inject
transports and use fixtures. A live operational run must state why a network request
is necessary and report the provider's returned request usage. Health checks should
exercise the local service and database only.

## Model release states

Model code, an offline artifact, a shadow recommendation path, paper tracking, and
promotion are separate deliverables. A predictive holdout win does not imply betting
profitability. Negative ROI, missing timestamp-aligned prices, subgroup instability,
or incomplete closing-line coverage keeps a model in zero-stake shadow/watchlist
mode. After the documented prospective gates and an explicit policy PR pass, the
decision layer may issue a policy-capped `BET` or `PASS` ticket. A ticket remains
manual decision support and never authorizes credential custody or order submission.

Postgres release tests require `POSTGRES_INTEGRATION_DATABASE_URL` in addition to
`RUN_POSTGRES_INTEGRATION=1`. That name must point to an isolated disposable test
database, never the operational `DATABASE_URL`. Normal NFL event and Phase 4
evidence reads exclude rows tagged `metadata.release_test = true`.
