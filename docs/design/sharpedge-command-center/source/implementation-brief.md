You are working on our existing Sports Betting Agent dashboard repo.

I am attaching the following design references and requirements:

1. Current dashboard screenshots showing the existing homepage and data modules.
2. New visual mockup: Homepage Dashboard.
3. New visual mockup: Today’s Card page.
4. New visual mockup: Performance page.
5. `style.md` — locked design system and visual rules.
6. `homepage-wireframe.md` — locked dashboard page structure and layout map.

Put yourself in PLAN MODE ONLY.

Do not edit files yet.
Do not refactor code yet.
Do not install packages yet.
Do not change backend logic yet.
Do not change database schemas, API routes, settlement logic, Telegram posting logic, card generation logic, or ledger calculations.

Your task is to inspect the repo and create a precise implementation plan for redesigning the frontend according to the attached mockups and markdown specifications.

Primary objective:

Redesign the existing one-page sports betting dashboard into a premium dark-mode “SharpEdge Command Center” with:

* Persistent left sidebar navigation
* App shell layout
* Dashboard homepage
* Today’s Card page
* Performance page
* Reusable UI components
* Clear separation between Actual Bets, Paper Recommendations, and Candidate Bets
* Better visual hierarchy
* Chart-based performance analytics
* Existing data logic preserved

Important design authority:

The attached `style.md` is the source of truth for:

* Colors
* Typography
* spacing
* cards
* buttons
* badges
* charts
* sidebar
* tables
* responsive behavior
* component naming
* interaction rules

The attached mockups are the visual target for:

* Overall layout
* dark premium style
* neon-lime accent usage
* sidebar structure
* card density
* chart-first analytics design
* page-level hierarchy

The attached `homepage-wireframe.md` is the source of truth for the Dashboard page structure.

Required pages to plan:

1. Dashboard
2. Today’s Card
3. Open Bets
4. Ledger
5. Performance
6. Model Audit
7. Market Review
8. Automation
9. Settings

For this first implementation phase, prioritize:

1. App shell and sidebar
2. Dashboard homepage
3. Today’s Card page
4. Performance page
5. Shared component system

The other pages can initially use placeholder layouts or lightweight versions if needed, but navigation should exist for all planned pages.

Before proposing the implementation plan, inspect and summarize:

1. Project structure
2. Frontend framework and routing system
3. Styling system currently used
4. Existing components
5. Current data-fetching pattern
6. Where current dashboard data comes from
7. Existing pages/routes
8. Existing charting library, if any
9. Existing button/card/table components, if any
10. Any dependencies that should be reused instead of replaced

Then produce a plan with the following sections:

## 1. Repo Findings

Summarize the current frontend architecture, including relevant files and folders.

## 2. Current Dashboard Data Map

Identify the current data modules and where they appear in the existing UI:

* Latest Card
* Open Bets
* Actual Ledger
* Polymarket Lines
* Paper Recommendations
* Automation Runs
* Date controls
* Generate Picks
* Settle Date
* Tracking Sheet
* Telegram Card status

Map each current module to its new destination page or component.

## 3. Proposed Route Structure

Recommend the final route/page structure.

Include likely routes such as:

* `/`
* `/dashboard`
* `/today-card`
* `/open-bets`
* `/ledger`
* `/performance`
* `/model-audit`
* `/market-review`
* `/automation`
* `/settings`

Use the repo’s actual routing conventions.

## 4. Proposed Component Architecture

Recommend reusable components, including:

* `AppShell`
* `Sidebar`
* `PageHeader`
* `MetricCard`
* `StatusBadge`
* `BetCard`
* `BetTable`
* `ChartCard`
* `ActionQueue`
* `AutomationRunItem`
* `FilterBar`
* `DateRangePicker`
* `EmptyState`
* `ErrorState`
* `SectionCard`
* `CommandButton`
* `RiskFlag`
* `OddsBadge`

For each component, specify:

* Purpose
* Props needed
* Which pages use it
* Whether it wraps existing logic or requires new UI work

## 5. Styling Implementation Plan

Explain how to implement the attached `style.md`.

Identify whether the repo uses:

* Tailwind
* CSS modules
* global CSS
* styled components
* shadcn/ui
* another component system

Then recommend the cleanest way to create the design tokens from `style.md`.

Preserve existing build conventions.

Do not introduce a new styling framework unless clearly necessary.

## 6. Dashboard Page Implementation Plan

Create a detailed plan for the Dashboard page using this layout:

* Sidebar
* Header
* Command metric cards
* Units Over Time chart
* Today’s Action Queue
* Open Bets Preview
* Latest Card Preview
* Model Audit Snapshot
* Market Review Snapshot
* Automation Health

For each section, identify:

* Source data
* Reusable components
* Empty state
* Loading state
* Actions/buttons
* Navigation targets

## 7. Today’s Card Page Implementation Plan

Create a detailed plan for the Today’s Card page.

It must include:

* Date selector
* Regenerate Card button
* Post to Telegram button
* Candidate / Posted / Actual Bets / Rejected tabs
* Candidate bet cards
* Best odds
* Model fair line/fair odds
* EV
* Confidence
* Suggested stake
* Risk flags
* Approve & Bet action
* Reject action
* View Analysis action
* Card notes
* Risk summary
* Telegram status

Important:

Candidate bets must not be visually confused with actual bets.
Only approved/marked bets should affect actual ledger or bankroll.

## 8. Performance Page Implementation Plan

Create a detailed plan for the Performance page.

It must include:

* Net units
* ROI
* Win rate
* Average odds
* CLV
* Total wagers
* Profit/loss
* Units Over Time
* Bankroll Over Time
* Drawdown
* ROI Over Time
* Closing Line Value
* Performance by Sport
* Performance by Bet Type
* Results Breakdown
* Top Sportsbooks

Important:

Performance metrics should be based on settled actual bets only.
Paper recommendations should be excluded unless clearly labeled in a comparison module.

## 9. Data Integrity and Safety Rules

Confirm how you will preserve:

* Existing data fetching
* Existing API contracts
* Existing settlement logic
* Existing Telegram posting logic
* Existing card generation logic
* Existing ledger calculations
* Existing automation triggers
* Existing environment variables
* Existing database schemas

Identify any areas where a backend change might be needed, but do not make those changes without approval.

## 10. Implementation Phases

Break the implementation into safe phases:

### Phase 1 — App Shell and Design Tokens

* Add/modify global layout
* Add sidebar
* Add header
* Add shared tokens/classes
* Add reusable base components

### Phase 2 — Dashboard Homepage

* Rebuild the dashboard page using existing data
* Add metric cards
* Add chart card
* Add action queue
* Add preview cards

### Phase 3 — Today’s Card Page

* Add full candidate review workflow UI
* Keep existing generation/posting logic
* Add approve/reject UI safely

### Phase 4 — Performance Page

* Add analytics page
* Use available ledger data
* Add charts and breakdown tables

### Phase 5 — Secondary Pages

* Open Bets
* Ledger
* Model Audit
* Market Review
* Automation
* Settings

### Phase 6 — Polish and QA

* Loading states
* Empty states
* Error states
* Responsive behavior
* Accessibility review
* Visual consistency pass

## 11. Risks and Questions

List any risks, ambiguities, or missing information before implementation.

Examples:

* Are chart datasets already available?
* Are paper recommendations stored separately from actual bets?
* Can candidate bets be approved as actual bets today?
* Are odds/stakes normalized in the current data model?
* Is there already a confidence score field?
* Are sportsbook names standardized?
* Does the app currently support multiple dates or date ranges?

## 12. Test Plan

Recommend how to test the redesign.

Include:

* Build check
* Type check
* Lint
* Existing test suite
* Manual UI walkthrough
* Data integrity checks
* Settlement flow check
* Telegram posting flow check
* Card generation flow check
* Navigation check
* Empty-state check

## 13. Files You Expect to Touch

After inspecting the repo, list the files you expect to create or modify.

Group them by:

* Layout/app shell
* Pages/routes
* Components
* Styles
* Charts
* Utilities/helpers
* Tests

Do not modify them yet.

## 14. Final Plan Summary

End with:

* Recommended first phase
* Estimated complexity
* Whether any dependency should be added
* Any questions that need my approval before implementation

Again: PLAN MODE ONLY. Do not make code changes until I approve the plan.
