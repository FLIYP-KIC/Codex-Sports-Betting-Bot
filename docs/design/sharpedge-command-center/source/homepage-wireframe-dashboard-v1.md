# Homepage Wireframe - Dashboard V1.0

## Page Name

Dashboard

## Page Purpose

The Dashboard is the main command center for the sports betting agent.

It should answer:

### ·What is the current bankroll status?

· Are we profitable?

·What is our open exposure?

·What bets are open?

·What picks were generated today?

·What needs review or settlement?

·Is the automation system healthy?

The Dashboard should not contain every record. It should provide previews and direct the user to the correct deeper page.

### Desktop Layout

Use a 12-column grid.

Main layout:


| Sidebar Header: Dashboard / Actions / Date / Connected |
| --- |
| Metric Cards |
| Units Over Time Chart Today's Action Queue |
| Open Bets Preview |Latest Card Preview |
| Model Audlit Snapshot | Market Review Snapshot | Automation |


<!-- 1 -->

Health

-

## Section 1 - Sidebar

### Position:

· Fixed left side

Width:

· Expanded: 248px

·Collapsed: 76px

### Navigation items:

1. Dashboard

2. Today's Card

3.Open Bets

4. Ledger

5. Performance

6. Model Audit

7. Market Review

8. Automation

9. Settings

### Bottom sidebar area:

### ·Agent status

·Connected badge

·Optional user/settings icon

Active page:

·Dashboard should be highlighted with green accent.

## Section 2 - Header

### Location:

·Top of main content area

<!-- 2 -->

Height:

·Approximately 72px

Left side content:

·Breadcrumb: Pages / Dashboard

· Title: Dashboard

·Subtitle: Bankroll, exposure, today's card, and model status.

Right side content:

· Date selector

·Generate Picks button

·Settle Bets button

· Connected badge

### Header action priority:

1.Generate Picks

2. Settle Bets

3. Date selector

4. Connected badge

## Section 3 - Command Metrics

### Location:

·Directly below header

Grid:

·7 cards across desktop when space allowS

· Wrap if needed

### Metric cards:

1. Bankroll

2. Net Units

3. ROI

4. Open Exposure

5. Today's Bets

6. Pending Close

7. Agent Status

### Card structure:

<!-- 3 -->


| LABEL<br>&#36;1,000.00<br>Small status text |
| --- |


### Example values:

·Bankroll:&#36;1,000.00

·Net Units: +3.42u

· ROI: +8.70%

·Open Exposure: &#36;72.00

· Today's Bets: 3

· Pending Close: 2

·Agent Status: Healthy

Color rules:

·Positive profit: green

·Negative profit: red

·Pending/review: amber

·Neutral: slate

·Healthy status:green

·Warning status: amber

· Failed status: red

## Section 4-Main Analytics Row

### Left Card: Units Over Time

Grid width:

· Columns 1-8

Height:

·Approximately 360px

Content:

·Section title: Units Over Time

·Subtitle: Actual settled performance

· Time range toggle:

·3D

·7D

<!-- 4 -->

30D

·Season

·Primary line chart:

·Net units over time

·Optional secondary line:

·Bankroll value

Chart details:

·Green line for positive units

·Red segments or markers for drawdown/loss periods if available

·Tooltip on hover

·Date on x-axis

·Units on y-axis

Footer stats inside chart card:

·Peak units

·Max drawdown

·Last settled bet

·CLV average, if available

### Right Card: Today's Action Queue

#### Grid width:

·Columns 9-12

#### Height:

·Match Units Over Time card

#### Purpose:

·Show what the user must act on today.

#### Queue items:

1. Review candidate bets

2. Settle open bets

3. Confirm latest card posted

4. Review failed automation

5. Check market review queue

#### Item structure:

<!-- 5 -->


| Status dot | Action title<br>Short description<br>Button or count |
| --- |


#### Example items:

3 candidate bets ready for review

·3 open bets pending settlement

·Telegram card posted at 12:15 PM

·0 failed automation runs

·194 market lines matched

#### Buttons:

·Review Card

· Settle Bets

· View Runs

·Open Market Review

## Section 5- Operations Row

**Left Card: Open Bets Preview**

Grid width:

·Columns 1-7

Height:

·Approximately 360px

### Purpose:

·Show current active exposure.

### Header:

·Title: Open Bets

·Subtitle: Actual wagers awaiting settlement

·Button: View Al1

<!-- 6 -->

### Content:

·List of 3-5 open bets max

·If mnore than 5, show +X more open bets

#### Bet item fields:

·Market type

· Selection

·Event

·Sportsbook

·Odds

·Stake

· Status

·Event date/time

Example item:

MONEYL INE

OPEN

Washington Nationals ML

Nationals at Giants

BetRivers +135 ·Stake 0.50u

#### Risk flags:

·Same-game correlation

·Duplicate market

·High exposure

·Event starting soon

#### Empty state:

·No open bets. All actual wagers are settled.

#### Right Card: Latest Card Preview

#### Grid width:

· Columns 8-12

Height:

·Approximately 360px

<!-- 7 -->

#### Purpose:

·Show today's generated betting card.

#### Header:

·Title: Latest Card

· Date

· Status badge:

·Draft

·Posted

·Partially Posted

·Locked

·Button: Open Card

### Content:

·Telegram posted status

· Generated time

·Number of candidates

· Top 3 candidate bets

Candidate item fields:

·Market type

· Selection

· Event

· Odds

·Sportsbook

·EV

· Status

Example item:

TOTAL

REVIEW

Under 10.5 Runs

Brewers at Athletics

Bovada +105· EV +5.3%

### Important rule:

·Latest Card may include candidate or recommended bets.

·It should not imply those bets were actually placed unless marked as actual.

<!-- 8 -->

## Section 6-System Row

Three equal cards.

### Card 1: Model Audit Snapshot

Grid width:

· Columns 1-4

### Purpose:

·Show model-only performance.

### Metrics:

·Paper record

· Paper ROI

·Paper net unnits

·Open paper recommendations

### Preview:

·Top paper recommendation

·Actual vs paper delta

### Button:

·Open Model Audit

### Card 2: Market Review Snapshot

### Grid width:

· Columns 5-8

### Purpose:

·Show line-shopping and external market status.

### Metrics:

### ·Matched lines

· Unmatched lines

·Review queue

·Priced sides

<!-- 9 -->

#### Preview:

·Best stale-line candidate

·Best sportsbook price

·Market-implied comparison

#### Button:

·Open Market Review

#### Card 3: Automation Health

#### Grid width:

· Columns 9-12

#### Purpose:

·Show whether the system is running properly.

#### Metrics:

·Latest run

·Failed runs

·Successful runs today

·Last settlement

·Last Telegram post

#### Run item structure:


| rundaily | SUCCESS |
| --- | --- |
| Jun 8, 12:16 PM |  |


#### Button:

#### ·Open Automation

### Status rules:

·All success: green

·One warning: amber

·Any failed critical job: red

<!-- 10 -->

#### Dashboard Data Hierarchy

The dashboard should prioritize information in this order:

1. Bankroll and performance

2. Open risk

3. Today's required actions

4. Latest generated card

5. Model/paper tracking

6. Market review

7. Automation health

### Dashboard Interaction Rules

#### Date Selector

Changing the date should update:

·Latest Card

·Today's Bets

·Pending Close

·Action Queue

·Automation runs for that date

It should not alter lifetime performance metrics unless a date range filter is explicitly selected.

### Generate Picks

Primary action.

#### Expected behavior:

·Starts card generation

·Shows loading state

·Updates Latest Card

·Adds automation run item

·Adds action queue item if picks need review

### Settle Bets

Secondary action.

Expected behavior:

·Runs settlement

<!-- 11 -->

·Updates open bets

· Updates ledger

·Updates units chart

·Adds automation run item

#### Open Card

Navigates to:

·Today's Cardpage

#### View All Open Bets

Navigates to:

·Open Bets page

### Open Model Audit

Navigates to:

·Model Audit page

#### Open Market Review

Navigates to:

·Market Review page

#### Open Automation

Navigates to:

·Automation page

#### Homepage Mockup Requirements

The visual mockup should show:

·Dark premium app shell

·Left sidebar

·Header with dashboard title and action buttons

·Command metric cards

·Large Units Over Time line chart

·Today's Action Queue

·Open Bets Preview

·Latest Card Preview

<!-- 12 -->

·Model Audit Snapshot

·Market Review Snapshot

·Automation Health

The mockup should feel:

·Premium

·Data-rich

·Clean

·Serious

·Betting-specific

·Similar to a trading terminal

·Not like a casino sportsbook

##### Target mockup ratio:

·16:10 desktop dashboard

·Recommended visual size:1440x900 or equivalent

<!-- 13 -->
