# Dashboard charts, CSV export, phone-friendly web — design

## Why

Finish FR13–FR15 of the final report before the CPSC 491 presentation. The
professor does not expect a downloadable app. Assume Jim, who the proposal
assigned export and shared dashboard work, is no longer involved.

## Goals

- Dashboard shows trends and graphs over all receipts the viewer may see.
- Reviewers can download receipts as CSV.
- A member can photograph and upload a receipt from a phone browser.

**Non-goals:** native app, PDF export, offline use, date-range filters, model
training, monitoring.

**Would count as failure:** a member seeing a colleague's data in a chart or
export, or the desktop layout getting worse.

## Approaches

| Area | Picked | Considered |
|---|---|---|
| Mobile | Responsive web with a camera button (agreed) | React Native: rebuilds login and upload, needs installation. Installable web app: extra setup, not needed |
| Charts (proposed) | Server totals, bars drawn with HTML/CSS: no new dependency | A chart library: richer, but more weight for three simple charts. Counting in the browser: needs every page of receipts |
| Export (proposed) | Server builds the CSV: reuses role scoping and redaction | Browser builds it: must page through the whole list |

## Design

### Dashboard
- `GET /api/v1/receipts/stats`: counts by status and risk level, receipts and
  total amount per week (last 12 weeks, by upload date), and flag counts by type.
- Admins get the whole business, members only their own receipts.
- Shadow flags are left out of the flag counts, since they do not affect scores.
- The page keeps the current cards and adds two charts: weekly volume and flag
  types. The cards stop being limited to the latest 100 receipts.

### CSV export
- `GET /api/v1/receipts/export`, with the same optional `status` filter as the list.
- One row per receipt: id, upload date, transaction date, merchant, amount,
  category, status, score, risk level, flag descriptions.
- Same role scoping as the list. Flag text goes through `present_receipts`, so
  members never see colleagues' receipt numbers. Shadow flags are labelled.
- Text cells starting with `=`, `+`, `-`, `@`, tab or return are prefixed with
  `'`, because merchant names come from uploaded images and a spreadsheet could
  run them as formulas.
- An **Export CSV** button on the Receipts page, using the current filter.

### Phone-friendly web
- Below tablet width the sidebar becomes a top bar with a menu.
- Upload gets a **Take photo** button (`capture="environment"`) beside file choice.
- Receipts, detail, team and policy pages fit a 375 px screen without the page
  scrolling sideways.
- The stale "CPSC 490 · v1.0" label is updated.

## Constraints

- No database migration.
- New routes are declared before `/{receipt_id}`.
- Demo setup stays as in `docs/deployment.md`.

## Testing

- Backend tests for stats and export: tenant isolation, member scoping,
  redaction, shadow flags, formula escaping.
- Frontend lint and build; screens checked at phone and desktop widths.
- One real photo upload from a phone before the presentation.

## Left to the builder

Chart styling, menu behaviour, column headings, file name.
