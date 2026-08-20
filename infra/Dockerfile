FROM ghcr.io/astral-sh/uv:0.11.6@sha256:b1e699368d24c57cda93c338a57a8c5a119009ba809305cc8e86986d4a006754 AS uv

FROM python:3.12-slim@sha256:2c941e860699f878900b0edc2403613c234d4b32eda3cc9fa7036991a2a63c4a

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:${PATH}"

COPY --from=uv /uv /uvx /bin/

RUN apt-get update \
    && apt-get upgrade --yes \
    && apt-get install --yes --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 mlbbot \
    && useradd --uid 1000 --gid mlbbot --create-home mlbbot

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY infra/postgres/migrations ./infra/postgres/migrations
# Install the exact production graph audited in CI. The project itself is copied
# into the image rather than editable-mounted at runtime.
RUN uv sync --frozen --no-dev --no-editable \
    && rm -f /bin/uv /bin/uvx \
    && rm -rf /root/.cache/uv

RUN mkdir -p /app/data && chown mlbbot:mlbbot /app/data
USER mlbbot

CMD ["mlb-bot", "serve", "--host", "0.0.0.0", "--port", "8000"]
