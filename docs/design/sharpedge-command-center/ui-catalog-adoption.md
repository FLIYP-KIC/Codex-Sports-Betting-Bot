# UI Catalog Adoption Notes

Private catalog: `https://github.com/FLIYP-KIC/UI-Component-Library`

The catalog is an audit-first component reference, not an npm package for direct import. This project uses copy/adapt adoption only.

## Catalog Guidance Read

- `README.md`
- `AGENTS.md`
- `CLAUDE.md`
- `AGENT-HANDOFF.md`
- `ui-catalog/docs/agent-quickstart.md`
- `ui-catalog/docs/component-selection-workflow.md`
- `ui-catalog/docs/catalog-adoption-guide.md`

## Selected Records

Foundation records used as design and implementation references:

- `shadcn-ui/button` - approved, MIT, low risk.
- `shadcn-ui/card` - approved, MIT, low risk.
- `shadcn-ui/badge` - approved, MIT, low risk.
- `shadcn-ui/tabs` - approved, MIT, low risk; client-only upstream, adapted with plain links/buttons where possible.
- `shadcn-ui/table` - approved, MIT, low risk.
- `shadcn-ui/select` - approved, MIT, low risk; native selects are used unless richer behavior is needed.
- `shadcn-ui/input` - approved, MIT, low risk.
- `shadcn-ui/skeleton` - approved, MIT, low risk.

Optional records reviewed but not adopted in this pass:

- `kokonut-ui/toolbar` - approved-with-controls, MIT, medium risk. Not copied because the current command surface can be implemented with simpler native buttons and `lucide-react`.
- `magic-ui/animated-list` - approved-with-controls, MIT, medium risk. Not copied because the first pass avoids a Motion runtime dependency.

## Adaptation Decisions

- No Tailwind or shadcn CLI was added.
- Components are implemented as local React/Next components with plain CSS tokens in `apps/dashboard/src/app/globals.css`.
- `lucide-react` is used for icons.
- `recharts` is used for chart rendering.
- Catalog provenance is recorded here rather than vendoring the private catalog into this repo.

## Safety Controls

- Do not bulk copy catalog records.
- Do not use deferred, approval-required, requires-review, not-recommended, discovery-only, marketplace, or community-snippet sources.
- Keep dependencies narrow and reviewable.
- Preserve reduced-motion CSS behavior for animated UI.
- Browser-test interactive command surfaces after adoption.
