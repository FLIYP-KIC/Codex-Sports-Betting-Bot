#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FIRECRAWL_DIR="${ROOT_DIR}/vendor/firecrawl"

if [[ ! -d "${FIRECRAWL_DIR}/.git" ]]; then
  mkdir -p "${ROOT_DIR}/vendor"
  git clone https://github.com/firecrawl/firecrawl.git "${FIRECRAWL_DIR}"
fi

cd "${FIRECRAWL_DIR}"
git pull --ff-only

if [[ ! -f ".env" ]]; then
  if [[ -f "apps/api/.env.example" ]]; then
    cp apps/api/.env.example .env
  else
    touch .env
  fi
fi

if ! grep -q '^PORT=' .env; then
  printf '\nPORT=3002\n' >> .env
fi

if ! grep -q '^HOST=' .env; then
  printf 'HOST=0.0.0.0\n' >> .env
fi

cat <<'EOF'
Firecrawl upstream repo is ready.

Review vendor/firecrawl/.env, then start the self-hosted stack with:

  cd vendor/firecrawl
  docker compose build
  docker compose up

Expected local API:

  http://localhost:3002

EOF

