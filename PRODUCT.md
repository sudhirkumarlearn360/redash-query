# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
- **Business / ops managers:** mostly non-SQL. Open published dashboards, rerun them and download data for their own work.
- **Leadership:** glance at KPI dashboards occasionally and need the headline numbers to read at once.
- **Data / analytics team:** write SQL all day in the editor, save queries, build and publish dashboards, request approval for heavy queries.
- **Approvers:** a role inside the data team that reviews heavy queries and approves, rejects or revokes them.

## Product Purpose
Simple Dash is an internal, Redash-style tool. It runs read-only SQL against the company's MySQL read database, then shows the results as tables, charts and dashboards. Success means:
- managers and leadership get trustworthy numbers without asking the data team;
- analysts go from question to shared dashboard fast;
- no query ever harms the production read database.

## Positioning
A guarded query tool. Every editor run gets an EXPLAIN health check first (Fast / Moderate / Slow / Will choke). Heavy queries are blocked until a second person approves the exact SQL. Every run and download is audited.

## Operating Context
- Used in-house on desktop browsers during the workday, alongside spreadsheets that receive the downloaded data (CSV/Excel).
- The target database is large and production-like, with tables of tens of millions of rows.
- Roles are Django groups: Viewers, Analysts and Approvers. Staff also use the Django admin.

## Capabilities and Constraints
- Server-rendered Django 5.2 templates with vanilla JS. Chart.js 4 and CodeMirror 5 load from cdnjs. There is no build step.
- Features:
  - SQL editor with a schema sidebar and autocomplete;
  - health check and optional AI review (Claude);
  - saved queries and an approval workflow;
  - dashboards (draft/published) with resizable widgets and drag reorder;
  - paged, sortable results;
  - downloads in CSV, Excel, JSON, HTML and TSV;
  - run and download history;
  - light/dark/auto theme.
- Constraint: the redesign must not change functionality, URLs, permissions or the JS behaviour the tests cover (118 tests).
- Terminology: Dashboard, Widget, Query, Health check, Approval, Heavy query, Viewer/Analyst/Approver.

## Brand Commitments
- The name is "Simple Dash".
- The palette is a neutral product palette, not tied to the Careers360 brand (user decision).
- It should feel like a professional enterprise CRM/business platform with no single reference product. The user asked for an uncluttered layout, a left sidebar for navigation, and small purposeful animations so it doesn't feel dull.

## Evidence on Hand
Only real data from the connected database and the seeded demo content exist (8 metadata queries, a "Database overview" dashboard, demo users). There are no logos, customers or claims, and none should be invented.

## Product Principles
1. Numbers first: the data and its state (fresh, loading, blocked, failed) are always the clearest thing on screen.
2. Safety is visible: health levels, approval state and audit trails are legible at a glance, never hidden.
3. Two speeds: managers need calm, obvious paths; analysts need dense, keyboard-fast tools. Neither slows the other.
4. Nothing silent: limits, caps and errors say what happened and what to do next.
