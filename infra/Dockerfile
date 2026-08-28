FROM ghcr.io/astral-sh/uv:0.12.5@sha256:e85be844203885286c60ffad8a858d48afb6c5a5c237ca0e67f12e74b8f174b1 AS uv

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

# The Python 3.14 base currently ships vulnerable global build-tool metadata.
# Runtime dependencies live in the locked /app/.venv, so remove the unused
# global copies rather than weakening the image vulnerability gate.
RUN python -m pip uninstall --yes msgpack setuptools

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
