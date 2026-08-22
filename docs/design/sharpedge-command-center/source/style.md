# SharpEdge Command Center — style.md

---

## 1. Product Goal

SharpEdge Command Center is a premium sports betting operations dashboard for managing an AI-assisted betting agent.

The app must help the user quickly answer:

- What is the bankroll today?
- Are actual bets profitable?
- What bets are currently open?
- What picks did the model generate today?
- Which picks need review or settlement?
- Are automation jobs running correctly?
- Are we beating the market through price shopping, CLV, and line movement?
- Are actual bets performing better or worse than paper recommendations?

The product should feel like a **private betting trading terminal**, not a casual sportsbook app.

---

## 2. Design Direction

**Style Name:** SharpEdge Command Center

### Core Feel

The visual direction should be:

- Dark
- Premium
- Data-first
- Analytical
- Operational
- Professional
- Slightly futuristic
- Similar to a trading desk or AI operations console

### Reference Blend

Use the following design influences:

- Enterprise sidebar dashboard structure
- Dark premium card-based analytics dashboard
- Bento-grid layout with large numbers
- Clean chart-first financial dashboard
- Minimal color, high contrast, strong hierarchy

### Avoid

Do not make the dashboard feel like:

- A casino app
- A fantasy sports app
- A colorful sportsbook homepage
- A cluttered admin panel
- A generic SaaS dashboard

---

## 3. Product Principles

### Data First

The most important numbers must be visible immediately:

- Bankroll
- Net units
- ROI
- Open exposure
- Today's bets
- Pending settlement
- Agent status

### Separate Actual From Paper

Actual wagers and model-only recommendations must never be visually confused.

**Definitions:**

- **Actual Bets:** Real tracked wagers that affect bankroll.
- **Paper Recommendations:** Model recommendations that were not actually bet.
- **Candidate Bets:** Today's generated picks pending review, approval, rejection, or posting.

### Action-Oriented

Every page should make the next action obvious:

- Generate picks
- Review pick
- Approve pick
- Reject pick
- Mark as actual bet
- Settle bet
- Repost card
- Review failed automation
- Export ledger

### Risk Visibility

The dashboard should constantly surface:

- Current bankroll
- Open exposure
- Maximum daily exposure
- Pending settlements
- Losing streaks
- Drawdown
- Stake sizing
- Correlation warnings
- Duplicated exposure warnings

---

## 4. App Shell

### Layout

The app uses a persistent left sidebar and a scrollable main content area.

**Desktop target:**

- Minimum width: `1440px`
- Target height: `900px+`
- Main canvas: dark charcoal
- Sidebar: fixed left
- Header: page-level, inside main content
- Main content: scrollable

### Sidebar

| Property | Value |
|---|---|
| Expanded width | `248px` |
| Collapsed width | `76px` |
| Background | `#0E1014` |
| Border | `1px solid rgba(255,255,255,0.08)` |
| Padding | Top/bottom: `20px` / Left/right: `14px` |
| Logo area height | `64px` |
| Navigation item height | `44px` |
| Navigation item radius | `12px` |
| Active nav background | `rgba(198,255,46,0.12)` |
| Active nav text | `#E9FF5A` |
| Inactive nav text | `#8B93A1` |
| Inactive hover background | `rgba(255,255,255,0.06)` |

### Sidebar Navigation

Primary nav items:

1. Dashboard
2. Today's Card
3. Open Bets
4. Ledger
5. Performance
6. Model Audit
7. Market Review
8. Automation
9. Settings

---

## 5. Main Content Layout

| Property | Value |
|---|---|
| Main content background | `#121419` |
| App background | `#0B0D10` |
| Content padding | Top: `28px` / Left/right: `32px` / Bottom: `40px` |
| Grid system | 12-column desktop grid, `16px` gap |
| Card radius | `18px` |
| Card padding | `20px` |
| Card background | `#181B21` |
| Elevated card background | `#1D2129` |
| Card border | `1px solid rgba(255,255,255,0.08)` |
| Card hover border | `1px solid rgba(198,255,46,0.22)` |
| Card shadow | `0 12px 32px rgba(0,0,0,0.24)` |

---

## 6. Header

| Property | Value |
|---|---|
| Page header height | ~`72px` |

**Header layout:**

- **Left side:** Breadcrumb, Page title, Subtitle
- **Right side:** Date selector, Generate Picks button, Settle Bets button, Connected status badge

| Element | Style |
|---|---|
| Page title | `28px / 36px`, weight `700`, color `#F4F7FB` |
| Page subtitle | `14px`, color `#8B93A1` |
| Breadcrumb | `12px`, color `#667085` |

---

## 7. Typography

**Primary font stack:** `Inter, Geist, Arial, sans-serif`

**Optional numeric font:** `JetBrains Mono, IBM Plex Mono, Geist Mono, monospace`

Use numeric fonts for: Bankroll, ROI, Odds, Units, Stake, CLV, EV, Records

### Type Scale

| Element | Size / Line Height | Weight |
|---|---|---|
| Page title | `28px / 36px` | `700` |
| Section title | `16px / 24px` | `700` |
| Card label | `11px / 16px`, uppercase, letter-spacing `0.06em` | `700` |
| Metric number | `30px / 38px` | `750` |
| Large hero number | `48px / 56px` | `800` |
| Body text | `14px / 20px` | `400` |
| Muted text | `13px / 18px`, color `#8B93A1` | — |
| Table text | `13px / 18px` | — |

---

## 8. Color Tokens

### Backgrounds

| Token | Value |
|---|---|
| App background | `#0B0D10` |
| Main content | `#121419` |
| Card surface | `#181B21` |
| Card elevated | `#1D2129` |
| Input surface | `#101318` |
| Table row | `#171A20` |
| Table row hover | `#20242D` |

### Borders

| Token | Value |
|---|---|
| Default border | `rgba(255,255,255,0.08)` |
| Strong border | `rgba(255,255,255,0.14)` |
| Accent border | `rgba(198,255,46,0.35)` |

### Text

| Token | Value |
|---|---|
| Primary text | `#F4F7FB` |
| Secondary text | `#B4BBC7` |
| Muted text | `#8B93A1` |
| Disabled text | `#596170` |

### Status Colors

| Token | Value |
|---|---|
| Positive / Profit / Success | `#C6FF2E` |
| Secondary positive | `#4ADE80` |
| Negative / Loss / Error | `#FF4D4F` |
| Warning / Review | `#FBBF24` |
| Info / Paper Model | `#60A5FA` |
| Neutral | `#94A3B8` |

### Betting-Specific Colors

| Token | Value |
|---|---|
| Actual bet | `#C6FF2E` |
| Paper recommendation | `#60A5FA` |
| Candidate bet | `#FBBF24` |
| Settled win | `#4ADE80` |
| Settled loss | `#FF4D4F` |
| Push | `#94A3B8` |
| Open | `#E9FF5A` |

---

## 9. Buttons

### Primary Button

**Use for:** Generate Picks, Post Card, Mark as Actual Bet, Save Settings

| Property | Value |
|---|---|
| Background | `#C6FF2E` |
| Text | `#0B0D10` |
| Border | none |
| Radius | `12px` |
| Height | `40px` |
| Padding | `0 16px` |
| Font size | `14px` |
| Font weight | `700` |
| Hover background | `#D8FF66` |

### Secondary Button

**Use for:** Open Card, Export, View Details, Open Tracking Sheet

| Property | Value |
|---|---|
| Background | `#20242D` |
| Text | `#F4F7FB` |
| Border | `1px solid rgba(255,255,255,0.1)` |
| Hover background | `#2A2F3A` |

### Danger Button

**Use for:** Delete, Reject, Mark Failed

| Property | Value |
|---|---|
| Background | `rgba(255,77,79,0.12)` |
| Text | `#FF6B6D` |
| Border | `1px solid rgba(255,77,79,0.24)` |

### Ghost Button

**Use for:** More details, Table actions, Icon actions

| Property | Value |
|---|---|
| Background | transparent |
| Hover background | `rgba(255,255,255,0.06)` |

---

## 10. Metric Cards

Used on: Dashboard, Ledger, Performance, Model Audit, Open Bets

| Property | Value |
|---|---|
| Height | `104px` |
| Padding | `18px` |
| Radius | `16px` |

**Structure:**
- Top: small uppercase label
- Middle: large number
- Bottom: delta, sublabel, or status

**Recommended metrics:** Bankroll, Net Units, ROI, Open Exposure, Today's Bets, Pending Close, Hit Rate, CLV, Profit/Loss, Agent Status

> Positive values use green. Negative values use red. Pending values use amber. Neutral values use slate.

---

## 11. Bet Cards

Used on: Dashboard preview, Today's Card, Open Bets, Latest Card, Paper Recommendations

| Property | Value |
|---|---|
| Minimum height | `108px` |
| Padding | `16px` |
| Radius | `14px` |

**Structure:**
- Top left: market type badge
- Top right: status badge
- Main: selection
- Subtext: event
- Footer left: sportsbook and odds
- Footer right: EV, stake, or result

**Market badges:** `MONEYLINE` `SPREAD` `TOTAL` `PROP` `PARLAY`

**Status badges:** `OPEN` `WIN` `LOSS` `PUSH` `REVIEW` `POSTED` `REJECTED` `SETTLED`

**Visual treatment:**
- Actual bet cards → subtle green accent border
- Paper recommendation cards → blue accent border
- Candidate/review cards → amber accent border
- Failed/rejected cards → red accent border

---

## 12. Tables

Used for: Ledger, Open Bets, Market Review, Automation, Model Audit

| Element | Style |
|---|---|
| Header height | `44px`, uppercase labels, `11px`, color `#8B93A1`, background `#14171D` |
| Row minimum height | `56px` |
| Row background | `#171A20` |
| Row border bottom | `1px solid rgba(255,255,255,0.06)` |
| Row hover | `#20242D` |

**Alignment rules:**
- Numbers → align right
- Event names → align left
- Bet descriptions → align left
- Status badges → align center or right
- Actions → align right

**Required features (where applicable):** Sorting, Filtering, Sticky header, Search, Export, Date range filter

---

## 13. Charts

Charts should be clean, readable, and minimal.

**Use charts for:** Units over time, Bankroll over time, ROI trend, Drawdown, CLV, Hit rate by bet type, Performance by sport, Exposure by sportsbook, Actual vs paper comparison

| Property | Value |
|---|---|
| Chart card padding | `20px` |
| Dashboard primary chart height | `320px` |
| Performance primary chart height | `420px` |
| Small card chart height | `180px` |
| Chart grid lines | `rgba(255,255,255,0.06)` |
| Primary line | `#C6FF2E` |
| Secondary line | `#60A5FA` |
| Negative/drawdown line | `#FF4D4F` |
| Axis labels | `#8B93A1` |
| Tooltip background | `#0E1014` |
| Tooltip border | `rgba(255,255,255,0.12)` |

**Chart interactions:** Hover tooltip, Time range toggles, Optional comparison lines, Clear empty state if no data

---

## 14. Status Badges

| Property | Value |
|---|---|
| Height | `24px` |
| Padding | `4px 8px` |
| Radius | `999px` |
| Font | `11px`, uppercase, weight `700` |

| Status | Text Color | Background |
|---|---|---|
| CONNECTED | `#C6FF2E` | `rgba(198,255,46,0.12)` |
| OPEN | `#E9FF5A` | `rgba(233,255,90,0.10)` |
| REVIEW | `#FBBF24` | `rgba(251,191,36,0.12)` |
| WIN | `#4ADE80` | `rgba(74,222,128,0.12)` |
| LOSS | `#FF4D4F` | `rgba(255,77,79,0.12)` |
| PUSH | `#94A3B8` | `rgba(148,163,184,0.12)` |
| FAILED | `#FF4D4F` | `rgba(255,77,79,0.12)` |
| SUCCESS | `#4ADE80` | `rgba(74,222,128,0.12)` |
| POSTED | `#60A5FA` | `rgba(96,165,250,0.12)` |
| PENDING | `#FBBF24` | `rgba(251,191,36,0.12)` |

---

## 15. Required Components

The frontend should be refactored around reusable components.

**Core components:**

- `AppShell`
- `Sidebar`
- `PageHeader`
- `MetricCard`
- `StatusBadge`
- `BetCard`
- `BetTable`
- `ChartCard`
- `ActionQueue`
- `AutomationRunItem`
- `FilterBar`
- `DateRangePicker`
- `EmptyState`
- `ErrorState`
- `SectionCard`
- `CommandButton`
- `RiskFlag`
- `OddsBadge`

---

## 16. Page Requirements

### Dashboard

Must include: Bankroll, Net units, ROI, Open exposure, Today's bets, Pending settlement, Agent status, Units over time chart, Today's action queue, Open bets preview, Latest card preview, Model audit snapshot, Market review snapshot, Automation health

### Today's Card

Must include: Generated card date, Candidate picks, EV, Confidence, Odds, Sportsbook, Suggested stake, Risk flags, Reasoning summary, Approve/reject actions, Post/repost actions

### Open Bets

Must include: All open actual bets, Total exposure, Event start time, Sportsbook, Stake, Odds, Status, Settlement action

### Ledger

Must include: Actual settled wagers only, Record, Hit rate, ROI, Net units, Profit/loss, Closing line, CLV (if available), Export action

### Performance

Must include: Units over time, Bankroll over time, ROI trend, Drawdown, Performance by sport, Performance by bet type, CLV analysis, Actual vs paper comparison

### Model Audit

Must include: Paper recommendations, Rejected picks, Actual vs paper comparison, Model ROI, Model record, EV bucket performance, Confidence calibration

### Market Review

Must include: Polymarket matched lines, Unmatched lines, Sportsbook comparisons, Stale-line alerts, Review queue

### Automation

Must include: Latest runs, Failed jobs, Card generation jobs, Settlement jobs, Telegram posting jobs, Retry buttons, Timestamps, Run status

### Settings

Must include: Bankroll, Unit size, Max stake per bet, Max daily exposure, Sportsbook configuration, Telegram integration, Automation schedule, Model thresholds

---

## 17. Interaction Rules

### Hover States

- **Cards:** Border becomes slightly brighter. Background becomes slightly elevated.
- **Buttons:** Primary button brightens. Secondary button background lightens.
- **Table rows:** Row background lightens.

### Loading States

Use skeleton loaders for: Metric cards, Bet cards, Charts, Tables, Automation logs

### Empty States

Every page needs a clean empty state. Examples:

- No open bets
- No card generated today
- No failed automation runs
- No market review items
- No paper recommendations
- No settled wagers for selected period

### Error States

Error cards should include:

- Red badge
- Short explanation
- Retry button
- Timestamp
- Optional technical details drawer

---

## 18. Responsive Behavior

Desktop-first.

### Desktop

- Full sidebar
- 12-column grid
- Multi-card analytics layout

### Tablet

- Collapsed sidebar
- 8-column grid
- Charts remain full width where needed

### Mobile

- Collapsed drawer or bottom navigation
- One-column card layout
- Tables become stacked cards
- Charts remain horizontally scrollable when needed

---

## 19. Implementation Rules

Do not change backend logic unless explicitly requested.

**Preserve:**

- Existing data fetching
- Existing settlement logic
- Existing Telegram posting logic
- Existing card generation logic
- Existing ledger calculations
- Existing automation triggers
- Existing API contracts

The redesign should primarily refactor the frontend into:

- A persistent app shell
- Focused pages
- Reusable components
- Better layout hierarchy
- Better data visualization

> The final result should feel like a **premium sports betting operations dashboard**.
