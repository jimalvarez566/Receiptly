# AI-Powered Expense Fraud Detection

Senior capstone project (CPSC 490/491) — an intelligent system that analyzes employee expense receipts to identify fraudulent submissions using computer vision, NLP, and machine learning.

## Stack

- **Backend:** FastAPI (Python 3.11+), SQLAlchemy async, PostgreSQL
- **AI/ML:** Tesseract OCR, imagehash (pHash), Gemini 2.5 Flash, scikit-learn (Phase 2)
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, shadcn/ui, React Router

## What's Built

### Backend — Fully Functional Fraud Detection Pipeline

Every receipt upload automatically runs the full pipeline:

```
Upload → OCR + pHash (parallel) → Duplicate Detection → Policy Validation → Fraud Scoring → Response
```

### OCR Service (`app/services/ocr.py`)
Extracts structured data from receipt images using Tesseract with a preprocessing pipeline:

| Field | Method |
|---|---|
| Merchant name | Largest-font line via Tesseract level-4 bounding boxes, boilerplate-filtered, top-60% zone |
| Transaction date | Regex across MM/DD/YYYY, YYYY-MM-DD, and month-name formats |
| Total amount | Keyword-anchored search (`total`, `amount due`), falls back to largest dollar figure |
| Line items | Per-line regex, stops at first footer keyword (subtotal/tax/total) |

Preprocessing: grayscale → upscale (min 1000px) → autocontrast → sharpen → binarize.

### Fraud Detection Services

**Duplicate Detector** (`app/services/duplicate_detector.py`)
- Computes a perceptual hash (pHash) of each uploaded image
- Compares against all existing hashes using Hamming distance (threshold ≤ 10/64 bits)
- Flags near-identical images even when re-photographed at different angles or brightness

**Policy Validator** (`app/services/policy_validator.py`)
- Evaluates all active `policy_rules` from the database
- Five rule types: `amount_limit`, `future_date`, `vendor_category`, `round_number`, `short_window_duplicate`
- Businesses created via `POST /api/v1/tenants` get the six default policy rules
  automatically; use `python seed_policies.py --tenant-id <id>` only to backfill a
  business created before that behavior existed.

**Fraud Scorer** (`app/services/fraud_scorer.py`)
- Combines all flags into a 0–100 risk score
- Weights by flag type and severity; diminishing returns for multiple flags
- Risk levels: `low` (0–29), `medium` (30–69), `high` (70–100)

**Pipeline Orchestrator** (`app/services/fraud_detection_pipeline.py`)
- Single `run_fraud_pipeline(receipt, db)` used by both upload and analyze endpoints
- Adding Phase 2 detectors requires one new call here

### Frontend — Prototype UI ✅

Dark fintech SaaS interface (Stripe/Linear aesthetic). Run locally with `npm run dev` from `frontend/`.

| Page | Route | Description |
|---|---|---|
| Dashboard | `/` | Summary cards — total, pending, approved, rejected, risk breakdown |
| Receipts List | `/receipts` | Paginated table with status filter; click any row to open detail |
| Receipt Detail | `/receipts/:id` | Original receipt image or PDF, fraud score, OCR fields, line items, fraud flags, approve/reject/re-analyze, "Why this score?" AI explanation |
| Upload | `/upload` | Drag-and-drop zone; redirects to detail page on success |
| Team | `/team` | Admin only. Invitation links (create, copy, revoke) |
| Join | `/join#token=...` | Opens an invitation link: sign up or log in, then join the business |

### API Endpoints (`/api/v1/`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET`    | `/health` | Health check |
| `POST`   | `/api/v1/receipts/upload` | Upload receipt → OCR + pHash (parallel) → fraud pipeline → store |
| `POST`   | `/api/v1/receipts/{id}/analyze` | Re-run fraud pipeline on existing receipt (clears old flags and cached explanation) |
| `POST`   | `/api/v1/receipts/{id}/explain` | Generate AI explanation via Gemini 2.5 Flash; cached after first call. See `GEMINI_EXPLAINER.md`. |
| `PATCH`  | `/api/v1/receipts/{id}/review` | Approve or reject a receipt; returns `original_receipt_id` for duplicates |
| `GET`    | `/api/v1/receipts/{id}` | Fetch receipt with fraud flags and OCR data |
| `GET`    | `/api/v1/receipts/{id}/image-url` | Returns a short-lived signed link to the receipt's original file (image or PDF). Members: own receipts only |
| `GET`    | `/api/v1/receipts` | List receipts (paginated, filterable by status) |
| `GET`    | `/api/v1/auth/me` | Current user + business memberships |
| `POST`   | `/api/v1/tenants` | Create a business |
| `GET`    | `/api/v1/tenants` | List your businesses |
| `GET`    | `/api/v1/tenants/{id}/members` | List members of a business |
| `POST`   | `/api/v1/tenants/{id}/members` | Add a member by email |
| `DELETE` | `/api/v1/tenants/{id}/members/{user_id}` | Remove a member |
| `POST`   | `/api/v1/tenants/{id}/invitations` | Create an invitation link (admin only; token returned once) |
| `GET`    | `/api/v1/tenants/{id}/invitations` | List invitations with status (admin only; never includes tokens) |
| `DELETE` | `/api/v1/tenants/{id}/invitations/{invitation_id}` | Revoke a pending invitation (admin only) |
| `POST`   | `/api/v1/invitations/preview` | Public. Body `{"token": ...}` → business name, role, expiry |
| `POST`   | `/api/v1/invitations/accept` | Login required, no `X-Tenant-ID`. Body `{"token": ...}` → joins the business |

Every `/api/v1/receipts/*` route requires a Supabase JWT **and** an `X-Tenant-ID`
header; `POST` / `GET /api/v1/tenants` require only the JWT.

Interactive docs: `http://localhost:8000/docs`

### Auth & multi-tenancy

- Authentication is handled by Supabase Auth (GoTrue). The frontend logs in
  against Supabase and sends the resulting JWT as `Authorization: Bearer <token>`
  on every request.
- The backend accepts both HS256 tokens (shared JWT secret) and ES256 tokens
  (verified against the project's JWKS at `/auth/v1/.well-known/jwks.json`,
  cached in memory). Supabase projects using asymmetric signing keys work
  without extra configuration.
- Data requests also carry `X-Tenant-ID: <id>` to select the active business.
  FastAPI verifies the JWT, checks the caller's membership in that business, and
  scopes every query by that tenant. `POST /api/v1/tenants` and
  `GET /api/v1/tenants` are the exceptions — they need only the JWT.
- Create a business with `POST /api/v1/tenants` (you become its admin). Add
  teammates with `POST /api/v1/tenants/{id}/members` — they must already have a
  Supabase account.
- Receipt images are stored in a Supabase Storage bucket named `receipts`, keyed
  by `{tenant_id}/{uuid}.{ext}`.
- Row-Level Security is enabled on every public table with no policies
  (deny-all), so the public anon key can read nothing. The backend connects as
  the `postgres` role, which bypasses RLS, so tenant isolation and roles are
  enforced in the backend. `tests/test_rls_coverage.py` fails if a new table is
  added without RLS enabled.

### Roles

Each membership has one of two roles:

| Role     | Can do                                                                                   |
| -------- | ---------------------------------------------------------------------------------------- |
| `admin`  | Manage members and policies, approve/reject receipts, re-run fraud analysis, see all receipts in the business |
| `member` | Upload receipts and see only the receipts they uploaded                                  |

- Denied actions return a 403 with a specific message explaining what was refused.
- A business must always keep at least one admin.
- Change a role with `PATCH /api/v1/tenants/{tenant_id}/members/{user_id}` and
  body `{"role": "admin"}` or `{"role": "member"}` (admin only).

### Inviting people

Admins use the **Team** page to create an invitation link for someone who may
not have an account yet.

- The link is shown once, when you create it. It works a single time and
  expires after 7 days. Pending links can be revoked from the Team page.
- The link is **not tied to an email address**: whoever has it can use it once,
  so share it privately.
- No emails are sent yet; copy the link and send it yourself.
- The token travels in the URL fragment (`/join#token=...`) and in request
  bodies, never in a URL path or query, so it stays out of server logs.

### Editing policies

Admins get a **Policies** page (hidden from members) to manage the business's
policy rules. The five rule types are `amount_limit`, `future_date`,
`vendor_category`, `round_number` and `short_window_duplicate`.

- Edit a rule's limits and parameters, or switch a rule on or off.
- Add a rule of an existing type (for example another `amount_limit` for a category).
- Delete a rule; the page asks for confirmation first.
- API: `GET/POST /api/v1/policy-rules`, `PATCH/DELETE /api/v1/policy-rules/{id}`
  (admin only; members get a 403).
- Changes apply to receipts analyzed afterwards. Use **Re-analyze** on older
  receipts to evaluate them against the current rules.

### Viewing receipt images

The receipt detail page shows the uploaded file (image or PDF) through a signed
link from `GET /api/v1/receipts/{id}/image-url`.

- Links expire after 5 minutes (change with `RECEIPT_IMAGE_URL_TTL_SECONDS`).
- Only people allowed to see the receipt get a link: admins for any receipt in
  the business, members for their own receipts only.
- Expiry stops new loads but does not recall a file a browser has already
  loaded. To cut a file off completely, delete its Storage object.

### Tests
The backend test suite (pytest) covers the fraud scorer, policy rules, hashing, auth, tenants and roles, policy editing, signed image URLs and invitations. Run it with `pytest` from `backend/`.

## Local Setup

**Prerequisites:** Python 3.11+, PostgreSQL 15, Tesseract OCR, Node.js 18+

### Backend

```bash
# 1. Create database
createdb fraud_detection

# 2. Install dependencies
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Configure environment
cp .env.example .env
# Edit .env with your database credentials

# 4. Run migrations
alembic upgrade head

# 5. Businesses created via POST /api/v1/tenants are auto-seeded with the 6
#    default policy rules. Only backfill an older business manually:
# python seed_policies.py --tenant-id <id>

# 6. Start server
uvicorn app.main:app --reload
```

### Environment

Copy `backend/.env.example` to `backend/.env` and fill in, from your Supabase
project dashboard:

- `DATABASE_URL` — the **session pooler** connection string (Connect → Session pooler:
  pooler host, port 5432), with the scheme changed to `postgresql+asyncpg://`, for the app
- `DATABASE_URL_DIRECT` — the same session pooler string, for Alembic (the direct
  `db.<project-ref>.supabase.co` host is IPv6-only)
- Not the transaction pooler (port 6543): it breaks asyncpg's prepared statements.
  See [`docs/deployment.md`](docs/deployment.md#which-database-connection-string).
- `SUPABASE_URL`, `SUPABASE_JWT_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`
- `SUPABASE_STORAGE_BUCKET` (default `receipts` — create this bucket, not public)

Run `cd backend && alembic upgrade head` to apply migrations.

### Frontend

```bash
cd frontend
npm install
npm run dev
# Opens at http://localhost:5173
```

## Deployment

The hosted demo runs the backend on Render (Docker, free), the frontend on
Vercel (free) and keeps using the existing Supabase project. Step-by-step
runbook, env vars, free-tier caveats and the presentation-day checklist:
[`docs/deployment.md`](docs/deployment.md).

## What's Next

### MVP Polish (before CPSC 490 submission)
- [ ] Deploy backend to Render, frontend to Vercel
- [ ] End-to-end test with 20 sample receipts
- [ ] Accuracy metrics on test dataset

### Phase 2 (CPSC 491)
- Gemini Vision fallback for low-confidence OCR
- Isolation Forest anomaly detection
- Analytics dashboard (employee risk clustering, fraud trends)
- Review workflow UI

## Project Docs

- [`PROJECT.md`](PROJECT.md) — goals, tech stack, success metrics
- [`IMPLEMENTATION.md`](IMPLEMENTATION.md) — architecture and technical decisions
- [`FRONTEND.md`](FRONTEND.md) — frontend design direction and page specs
- [`GEMINI_EXPLAINER.md`](GEMINI_EXPLAINER.md) — spec for the "Why this score?" AI explanation feature
- [`API.md`](API.md) — full API reference
- [`TODO.md`](TODO.md) — full task breakdown by semester
- [`docs/deployment.md`](docs/deployment.md) — deployment runbook (Render, Vercel, Supabase)
