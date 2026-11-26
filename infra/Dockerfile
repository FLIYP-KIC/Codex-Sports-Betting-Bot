FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv

FROM python:3.14-slim@sha256:cae66f2ef0ec51a9891263eeee7f987dacf0a9879e8aa9353d5606e0530619a5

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
COPY docs/model-policies/nfl-paper-moneyline-v0.1.0.json ./docs/model-policies/nfl-paper-moneyline-v0.1.0.json
# Install the exact production graph audited in CI. The project itself is copied
# into the image rather than editable-mounted at runtime. The base image's unused
# global pip includes a third-party vendor SBOM that reports build-time packages
# as installed, so remove pip after the locked application environment is complete.
RUN uv sync --frozen --no-dev --no-editable \
    && /usr/local/bin/python -m pip uninstall --yes pip \
    && rm -f /bin/uv /bin/uvx \
    && rm -rf /root/.cache/uv

RUN mkdir -p /app/data && chown mlbbot:mlbbot /app/data
USER mlbbot

CMD ["mlb-bot", "serve", "--host", "0.0.0.0", "--port", "8000"]
