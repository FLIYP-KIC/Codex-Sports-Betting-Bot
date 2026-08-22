# SharpEdge Command Center Design Index

This folder contains the dashboard redesign references and implementation notes for the SharpEdge Command Center UI.

## Source References

- `source/homepage-wireframe-dashboard-v1.md` - dashboard homepage wireframe and content hierarchy.
- `source/style.md` - visual system, tokens, layout rules, and component guidance.
- `source/implementation-brief.md` - implementation planning brief and safety constraints.
- `assets/README.md` - screenshot/mockup asset status.
- `ui-catalog-adoption.md` - private UI Component Library intake notes and controls.

## Implementation Guardrails

- Actual bet ROI, money up/down, hit rate, and bankroll metrics must read actual bets only.
- Paper recommendations are model-audit data and must not affect actual ledger metrics.
- Candidate bets must not look like placed bets until confirmed as actual bets.
- Existing card generation, settlement, Telegram posting, Polymarket ingestion, schema, and environment behavior should remain authoritative.

## First Build Priority

1. App shell, sidebar, and shared command-center components.
2. Dashboard summary page.
3. Today’s Card page and date-specific card page.
4. Performance analytics page.
5. Secondary pages for ledger, market review, model audit, automation, and settings.
