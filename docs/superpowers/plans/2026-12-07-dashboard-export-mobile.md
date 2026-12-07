# Dashboard Charts, CSV Export, Phone-Friendly Web Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Finish FR13–FR15: dashboard graphs, CSV export, and a web app usable from a phone.

**Architecture:** Two read-only endpoints compute stats and CSV on the server with the same role scoping as the receipt list. The React pages consume them; layout changes are Tailwind breakpoints only.

**Tech Stack:** FastAPI, SQLAlchemy async, pytest, React, Tailwind. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-07-dashboard-export-mobile-design.md`

## Global Constraints

- No database migration.
- New routes are declared before `/{receipt_id}`.
- Members see only their own receipts; export flag text goes through `present_receipts`.
- Phone width is 375 px; the desktop layout (`md:` and up) stays as it is.

## Review Focus

- A business with no receipts: zeroed stats and a header-only CSV.
- Merchant names with commas, quotes, newlines or non-English letters survive the CSV.
- Receipts with no amount or date do not break totals or rows.
- Receipts older than 12 weeks count in totals but not in the weekly chart.
- A failed export shows an error on the page.

---

### Task 1: Stats and export endpoints

**Files:** create `backend/app/services/receipt_reports.py`, `backend/tests/test_receipt_reports.py`; modify `backend/app/api/v1/receipts.py`.

**Produces:**
- `GET /api/v1/receipts/stats` → `{total, by_status{pending,flagged,analyzed,approved,rejected}, by_risk{low,medium,high}, weekly[{week_start,count,amount}] (12, oldest first, Monday weeks, zero-filled), flag_types{duplicate,policy_violation,anomaly}}`
- `GET /api/v1/receipts/export?status=` → UTF-8 (BOM) `text/csv` attachment

- [ ] Write failing tests for both endpoints (scoping, isolation, redaction, shadow, escaping, review-focus cases).
- [ ] Run `pytest tests/test_receipt_reports.py`; expect failures.
- [ ] Implement; run the full suite; commit.

### Task 2: Dashboard charts and export button

**Files:** modify `frontend/src/lib/api.ts`, `pages/Dashboard.tsx`, `pages/ReceiptsList.tsx`.

**Produces:** `api.getReceiptStats(): Promise<ReceiptStats>`, `api.exportReceipts(status?: string): Promise<Blob>`.

- [ ] Add the client calls, the two bar charts and the Export CSV button; `npm run lint && npm run build`; commit.

### Task 3: Phone layout and camera upload

**Files:** modify `components/Layout.tsx`, `pages/{Upload,ReceiptsList,ReceiptDetail,Team,Policies,SelectBusiness}.tsx`, `components/PolicyRuleForm.tsx`.

- [ ] Top bar with menu below `md`; Take photo button (`capture="environment"`); wrap or scroll wide rows.
- [ ] `npm run lint && npm run build`; check screens at 375 px and desktop; commit.
