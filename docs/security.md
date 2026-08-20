# Local security baseline

## Required runtime posture

- Postgres and the signed worker publish to `127.0.0.1` by default.
- Postgres and worker secrets have no documented default and Compose refuses to start
  without a database password.
- Worker, scheduler, and migration containers drop Linux capabilities, prohibit
  privilege escalation, use a read-only root filesystem, constrain process count,
  and use a bounded temporary filesystem.
- The worker does not publish OpenAPI or interactive documentation, does not disclose
  model paths from readiness, and rejects request bodies larger than 1 MiB. Its v2
  HMAC signature covers the HTTP method, canonical path, timestamp, one-time nonce,
  and exact body. A bounded process-local nonce guard rejects replay while a signature
  is valid.
- The dashboard remains loopback-only. It has state-changing server actions and must
  not be exposed remotely until user authentication, authorization, CSRF review, and
  rate limiting are implemented. Its manual daily-generation action does not request
  live odds unless `DASHBOARD_ALLOW_ODDS_FETCH=true` is explicitly configured.
- Firecrawl and Crawl4AI are disabled unless explicitly configured. A crawler must be
  authenticated, loopback/internal-only, least-privileged, and restricted by the
  application's URL allowlist before any tunnel or public route is enabled.
  Crawl4AI is isolated on a dedicated bridge shared only with the worker; it cannot
  join the Postgres application network. Firecrawl collection is skipped when its
  API credential is absent.
- Serialized model files are read into a bounded buffer, checked against an explicit
  trusted SHA-256 from the environment, and only then passed to `joblib`. Training
  records the generated digest, but activating a new artifact remains a separate
  operator decision.

## Secret rotation

Run `python3 scripts/local_secrets.py init` for a new environment. For an existing
Postgres volume, run `python3 scripts/local_secrets.py rotate`: it creates a protected
recovery file, executes `ALTER ROLE` through the current connection, atomically
updates the mode-`0600` `.env`, and rotates the worker secret without printing either
credential. Recreate `worker` and `scheduler` afterward, then verify the old
credentials fail. Changing Compose's `POSTGRES_PASSWORD` alone never changes the role
password in an initialized database volume. If rotation is interrupted, preserve
`.env.next` until one of the old/new database connections has been verified.

Rotate provider keys at the provider if they ever appear in Git, logs, shell history,
screenshots, or a public URL. Never use placeholders from old documentation.

Do not print a rendered Compose configuration into shared logs: `docker compose
config` expands `env_file` values. Use `docker compose config --quiet` for validation
or inspect only explicitly selected non-secret container fields.

## Signed worker requests

Use `security.sign_request()` to generate the `X-Worker-Timestamp`,
`X-Worker-Nonce`, and `X-Worker-Signature` headers. The method and path passed to the
signer must exactly match the request. A signature for `GET /cards/latest` cannot be
reused on a scoring or ingestion endpoint.

The replay store is intentionally process-local because this deployment runs one
loopback worker. Restarting the worker clears it, and a future multi-worker or remote
deployment requires a shared nonce store plus endpoint rate limits before exposure.

## Model artifact trust

Set `MLB_BOT_MART_MODEL_SHA256` and `MLB_BOT_RUNLINE_MODEL_SHA256` to the reviewed
digests recorded in the corresponding sanitized manifest under
`docs/model-artifacts/`. A new training run writes its digest into `metrics.json` but
does not update these trusted values automatically. Never calculate the expected
value from the same untrusted file immediately before loading it.

## Known residual risks

- The process-local nonce store does not survive a restart and no endpoint rate limit
  exists. Loopback binding remains mandatory.
- Provider APIs that authenticate in query parameters can expose a key through an
  upstream access log. Clients must redact full URLs and must revalidate redirect
  destinations before following them.
- GitHub branch protection and native private-repository security features depend on
  the account plan. CI and PR-only repository rules provide process controls but do
  not technically prevent an administrator from pushing to `main`.
- Serialized Python model files can execute code while loading. Digest verification
  detects replacement but does not make an untrusted model safe; manifests and model
  files are accepted only through a reviewed release process.
- Crawl4AI's Chromium launch still requires a host-specific user-namespace/seccomp
  review. Dedicated network and container controls reduce exposure but do not make
  the browser fully sandboxed, so the profile remains disabled by default.
