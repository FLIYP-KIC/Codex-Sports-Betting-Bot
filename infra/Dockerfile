FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 mlbbot \
    && useradd --uid 1000 --gid mlbbot --create-home mlbbot

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY infra/postgres/migrations ./infra/postgres/migrations
# Editable install keeps migration discovery rooted at /app/infra while the
# source itself remains immutable inside the image layer.
RUN python -m pip install --editable .

RUN mkdir -p /app/data && chown -R mlbbot:mlbbot /app
USER mlbbot

CMD ["mlb-bot", "serve", "--host", "0.0.0.0", "--port", "8000"]
