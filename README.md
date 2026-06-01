# Codex Sports Betting Bot

MLB-first sports betting research and bet-selection scaffold.

This repository is designed to separate the parts that should stay deterministic
(data ingestion, feature generation, model calibration, EV math, bankroll limits,
and audit logging) from the parts that can use an LLM later (summarizing why a
model-backed edge exists).

## Current Scope

- Sport: MLB
- Initial markets: moneyline, run line, full-game totals, first-five sides/totals
- Later markets: pitcher props, batter props, team totals, NRFI/YRFI, carefully
  capped correlated SGPs
- Role: bet selection and research automation, not automatic wager placement

## Key Documents

- [Prompt evaluation](docs/prompt-evaluation.md)
- [Data source catalog](docs/data-source-catalog.md)
- [Architecture](docs/architecture.md)

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Fill `.env` with only the providers you plan to use. Do not commit real keys.

## Quick Checks

```bash
python scripts/check_config.py
python -m compileall src scripts
pytest
```

## Design Principles

- Always compare model probability to current best available price.
- Pass when projected edge is below threshold or data freshness is insufficient.
- Keep stake sizing deterministic and independent from narrative confidence.
- Track closing-line value, hit rate, EV estimate, realized P/L, and calibration.
- Build MLB well first, but keep data adapters sport-agnostic where possible.

