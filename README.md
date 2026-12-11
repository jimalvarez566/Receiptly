# Receiptly — AI-Powered Expense Fraud Detection

Senior capstone project, California State University, Fullerton (CPSC 490 → CPSC 491, advisor Dr. Kanika Sood). Receiptly analyzes employee expense receipts to identify suspicious reimbursement claims before approval, using OCR, perceptual hashing, configurable policy rules, and explainable risk scoring.

**Team:** Jim Alvarez, Evan Miller, Syon Chau

**Status:** Spring 2026 MVP complete. In September 2026 the backend moved to Supabase (Postgres, Auth, Storage) with multi-business tenancy. Fall 2026 (CPSC 491) continues toward a deployable product — see [Fall 2026 Roadmap](#fall-2026-roadmap-cpsc-491).

Receiptly is decision support, not automation: it surfaces evidence and a risk score for a human reviewer. It does not approve reimbursements on its own.

## Stack

| Layer | Technology |
|---|---|
| Backend API | FastAPI, Python 3.11+, async |
| Database | Supabase Postgres (pooled connection for the app, direct for migrations), SQLAlchemy async, Alembic |
| Auth | Supabase Auth — HS256 and ES256/JWKS JWTs, verified in FastAPI |
| File storage | Supabase Storage, private `receipts` bucket keyed by `{tenant_id}/{uuid}.{ext}` |
| Receipt extraction | PaddleOCR (PP-OCRv6) + geometry-aware field parsing; chosen over Tesseract by the eval harness in `backend/eval/` |
| Duplicate detection | `imagehash` difference hash (dHash) of the receipt's text region |
| AI explanation | Gemini 3.5 Flash-Lite |
| Anomaly detection | scikit-learn + historical pattern features (Fall 2026) |
| Web frontend | React 18, TypeScript, Vite, Tailwind CSS, shadcn/ui, React Router |
| Mobile | Mobile capture/upload client (Fall 2026) |
| Testing | pytest (local Postgres test database) + manual end-to-end |
| Deployment | Class presentation: backend on a laptop behind a Cloudflare tunnel, frontend on Vercel; Supabase hosts data, auth, and files |

## What's Built

The Spring 2026 MVP pipeline, plus Supabase multi-tenant auth added in September 2026.

Every receipt upload automatically runs the full pipeline:

```
Upload → OCR → image hash → Categorization → Duplicate Detection → Policy Validation → Anomaly Detection → Fraud Scoring → Response
```

### OCR Service (`app/services/ocr/`)
Extracts structured data from receipt images using PaddleOCR. Paddle returns separate text boxes, so `paddle.py` first rebuilds printed lines from box geometry (undoing the page's tilt so an item's name and price on a slanted phone photo land on one line); `common.py` then parses the fields:

| Field | Method |
|---|---|
| Merchant name | Tallest reconstructed line, boilerplate-filtered, in the top 60% of the receipt's text |
| Transaction date | Regex across MM/DD/YYYY, YYYY-MM-DD, and month-name formats |
| Total amount | Keyword-anchored search (`total`, `amount due`), falls back to largest dollar figure |
| Line items | Per-line regex, stops at first footer keyword (subtotal/tax/total) |

Model size is set by `OCR_PADDLE_MODEL` (`tiny` / `small` / `medium`, default `small`). Models download on first use and load on the first upload, which takes a few seconds.

### Fraud Detection Services

**Duplicate Detector** (`app/services/duplicate_detector.py`)
Flags a receipt as a duplicate of another in the business when either signal matches:
- **Image**: hashes only the receipt, not the whole photo. OCR reports the tilted rectangle around the receipt's text (ignoring stray text beside it, such as a laptop or cable), which is flattened, evened out for shadows, and hashed (dHash); hashes within 10/64 bits match. Catches re-uploads and near-identical photos: about 9 in 10 simulated re-photographs, with no false matches between different receipts. Hashes carry a `t1:` prefix; older whole-photo hashes are only compared with each other
- **Content**: same total, same date, and a printed time of day in common, with text that reads alike (≥ 50% of words shared). Catches another photo of the same receipt when the image changes too much to hash, e.g. crumpled or on a different table. The time keeps the same order bought on another day, or later the same day, from matching. When either date wasn't read, the time must match to the second

**Categorizer** (`app/services/categorizer.py`)
- Sets each receipt's category, which `vendor_category` and per-category `amount_limit` rules check
- Scores the business's categories: a keyword or business-type word ("Grille", "Suites") in the merchant name counts 3, a word typical of that kind of receipt ("Server", "Table", "Gratuity"; "Folio", "Nights"; "Toner") anywhere on it counts 1; 2 points needed
- Words match whole (plurals included), so "inn" no longer matches "Dinner"

**Policy Validator** (`app/services/policy_validator.py`)
- Evaluates all active `policy_rules` from the database
- Five rule types: `amount_limit`, `future_date`, `vendor_category`, `round_number`, `short_window_duplicate`
- Businesses created via `POST /api/v1/tenants` get the nine default rules (six
  policy, three anomaly) automatically; run `python seed_policies.py --tenant-id <id>`
  to backfill a business created before a rule existed — it only adds missing rules.

**Anomaly Detector** (`app/services/anomaly_detector.py`)
- Compares each receipt with the business's earlier receipts (never across businesses); the employee is the submitting user
- `amount_outlier` — two rules, weekly and monthly: the employee's spend for the calendar week (Mon–Sun) or month of the receipt's date is far above their usual week or month (median/MAD robust z-score ≥ 3.5 and ≥ 2× the median); employees with under 5 other weeks or months are compared with every employee in the business
- `content_match` — an earlier receipt with the same merchant, date and total, from another employee (double claim) or the same one (resubmission with a new photo)
- Configured per business as `policy_rules` rows. All start in **shadow mode**: flags are stored and shown (labelled "shadow") but add nothing to the score or status until the rule's `"shadow"` parameter is set to `false`

**Fraud Scorer** (`app/services/fraud_scorer.py`)
- Combines all flags into a 0–100 risk score
- Weights by flag type and severity; diminishing returns for multiple flags; shadow-mode flags are ignored
- Risk levels: `low` (0–29), `medium` (30–69), `high` (70–100)

**Pipeline Orchestrator** (`app/services/fraud_detection_pipeline.py`)
- Single `run_fraud_pipeline(receipt, db)` used by both upload and analyze endpoints
- Adding a new detector requires one new call here

### Frontend — Reviewer UI

Dark fintech SaaS interface (Stripe/Linear aesthetic). Run locally with `npm run dev` from `frontend/`.

| Page | Route | Description |
|---|---|---|
| Dashboard | `/` | Review-queue cards, then for a chosen range (30 days, 90 days, 12 months, all time): spend over time (total vs. flagged, line), spend by category and flags by type (bars), and an employees table (admins only) |
| Receipts List | `/receipts` | Paginated table with status filter and CSV export; click any row to open detail |
| Receipt Detail | `/receipts/:id` | Original receipt image or PDF, fraud score, OCR fields, line items, fraud flags, approve/reject/re-analyze, "Why this score?" AI explanation |
| Upload | `/upload` | Drag-and-drop zone, plus **Take photo** on phones and **Use camera** (live webcam view) on laptops; redirects to detail page on success |
| Team | `/team` | Admin only. Invitation links (create, copy, revoke) |
| Join | `/join#token=...` | Opens an invitation link: sign up or log in, then join the business |

### API Endpoints (`/api/v1/`)

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET`    | `/health` | Health check |
| `POST`   | `/api/v1/receipts/upload` | Upload receipt → OCR → image hash → fraud pipeline → store |
| `POST`   | `/api/v1/receipts/{id}/analyze` | Re-run fraud pipeline on existing receipt (clears old flags and cached explanation) |
| `POST`   | `/api/v1/receipts/{id}/explain` | Generate AI explanation via Gemini 3.5 Flash-Lite; cached after first call. See `GEMINI_EXPLAINER.md`. |
| `PATCH`  | `/api/v1/receipts/{id}/review` | Approve or reject a receipt; returns `original_receipt_id` for duplicates |
| `GET`    | `/api/v1/receipts/{id}` | Fetch receipt with fraud flags and OCR data |
| `DELETE` | `/api/v1/receipts/{id}` | Delete a receipt and its file. Admins: any in the business; members: own receipts until approved or rejected |
| `GET`    | `/api/v1/receipts/{id}/image-url` | Returns a short-lived signed link to the receipt's original file (image or PDF). Members: own receipts only |
| `GET`    | `/api/v1/receipts` | List receipts (paginated, filterable by status) |
| `GET`    | `/api/v1/receipts/stats?range=30d\|90d\|12m\|all` | Dashboard numbers: review-queue counts now, plus spend over time, by category, flags by type and (admins) per employee for the range, by transaction date. Members: own receipts only |
| `GET`    | `/api/v1/receipts/export` | CSV download (optional `status`). Members: own receipts only |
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

### Synthetic business (demo data and detector accuracy)

Ten real receipts can't train or evaluate a detector, so `backend/synthetic/`
generates a year of labelled receipts for a made-up business: seven employees
with department-shaped habits (trips, client dinners, equipment, parking),
seasonal volume, and about 10% planted fraud across the ACFE's expense-fraud
schemes (resubmitted and shared receipts, inflated totals, split checks, meals
kept just under the limit, a spending spike, personal purchases, late-night bar
tabs). Receipt text is written the way OCR reads a printed receipt, so the real
categorizer and duplicate checks run on it unchanged.

```bash
cd backend
python seed_synthetic_business.py --admin-from-tenant <one of your business ids>
python -m synthetic.evaluate --tenant-id <new id>      # detection report again
python seed_synthetic_business.py --remove <new id>   # only removes synthetic businesses
```

Seeding inserts receipts in submission order and runs each through the real
fraud pipeline, then reviews older ones the way a manager would. It ends with a
detection report: per scheme, how many planted receipts got a scored flag and
from which detector, plus recall, false-positive rate and per-detector
precision. Same `--seed`, same receipts, so reports before and after a change
are comparable. `--with-images` also uploads each receipt's picture to Storage.

**Isolation Forest (planned).** The synthetic business is its test bed: it
gives a year of history per employee and labels to measure against. A model
would score each receipt on features such as amount relative to the employee's
and the category's usual, hour and weekday, days from purchase to submission,
merchant novelty for the employee, and the employee's recent submission rate,
trained on the business's own history and introduced in shadow mode like the
other anomaly rules. It is judged with `synthetic.evaluate` against today's
detectors on the same seed, and against the schemes they miss (threshold
hugging, split checks, after-hours spending).

### Tests
The backend test suite (pytest) covers the fraud scorer, policy rules, hashing, auth, tenants and roles, policy editing, signed image URLs and invitations. Run it with `pytest` from `backend/`.

CI: every PR runs the backend tests, frontend lint and frontend build on GitHub Actions (`.github/workflows/ci.yml`).

## Local Setup

**Prerequisites:** Python 3.11–3.13, Node.js 20.19+ (required by Vite 8 / ESLint 10), access to the team's Supabase project, and a local PostgreSQL 15 for running tests

### Backend

```bash
# 1. Create the local *test* database (app data lives in Supabase)
createdb fraud_detection_test

# 2. Install dependencies
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Configure environment
cp .env.example .env
# Fill in the Supabase values — see Environment below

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
cp .env.example .env
# Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY (Supabase dashboard → API);
# VITE_API_URL defaults to http://localhost:8000. The app will not load without them.
npm run dev
# Opens at http://localhost:5173
```

## Deployment

For the class presentation the backend runs on a laptop and is shared through a
temporary Cloudflare tunnel, and the frontend is hosted on Vercel. Supabase
(database, auth, storage) is already hosted. Runbook, env vars and the
presentation-day checklist: [`docs/deployment.md`](docs/deployment.md).

## Fall 2026 Roadmap (CPSC 491)

Full detail in [`CPSC_491_Project_Proposal - Evan Miller, Syon Chau, Jim Alvarez.pdf`](CPSC_491_Project_Proposal%20-%20Evan%20Miller,%20Syon%20Chau,%20Jim%20Alvarez.pdf). The semester extends the MVP rather than rebuilding it, in four phases with weekly checkpoints.

### September — Foundation and Core Infrastructure
- [ ] Audit the current extraction pipeline and benchmark candidate replacement libraries/engines against a fixed baseline receipt set
- [ ] Integrate the chosen extraction path; improve preprocessing and low-confidence handling
- [ ] Expand the database schema for scalability, company ownership, and mobile-facing needs
- [ ] Establish baseline extraction metrics so accuracy changes are measurable

### October — Feature Enhancements and Dashboard
- [x] User authentication — Supabase Auth with HS256 and ES256/JWKS verification *(landed early, September)*
- [x] Business-level data separation — every receipt query is tenant-scoped, and each new business is seeded with default policies *(landed early, September)*
- [ ] Company-specific customization of policies, limits, categories, and reviewer settings (per-business rules exist, but there's no API or UI to edit them yet)
- [x] Historical pattern/anomaly detection wired into the fraud-scoring pipeline *(in shadow mode pending Week 8 tuning)*
- [x] Dashboard statistics, risk summaries, trends, and graphs
- [ ] Anomaly threshold tuning

### November — Additions and Development
- [x] Mobile receipt capture/upload (phone-friendly web app)
- [x] CSV export for review reports
- [ ] Additional model training/tuning and evaluation on diverse receipt samples
- [ ] Production configuration, services, migrations, and release checklist

### December — Deployment and Monitoring
- [ ] Deploy and validate end-to-end (web + mobile upload, analysis, review, export)
- [ ] Monitoring for false positive rate, processing time, database errors, and AI API costs
- [ ] Final evaluation, documentation, and handoff materials

### Evaluation Metrics
Precision, recall, F1, false positive rate, extraction/OCR accuracy, and per-receipt processing time, measured against the baseline established in September.

### Ownership

| Member | Primary area |
|---|---|
| Jim Alvarez | Receipt intelligence and extraction accuracy; CSV/PDF report export; dashboard (shared with Evan) |
| Evan Miller | Analytics; advanced fraud and anomaly detection; dashboard (shared with Jim) |
| Syon Chau | Backend/frontend integration; multi-business operations; user authentication; mobile scanning/upload |

Integration, testing, deployment, and final documentation are collaborative.

### Known Risks
- Extraction stays inconsistent on blurry, low-contrast, or unusual layouts → benchmark multiple approaches, improve preprocessing, add low-confidence fallback, track accuracy
- Anomaly detection produces too many false positives → tune on diverse receipts, track FPR, keep signals explainable, preserve human review
- Mobile integration overruns → ship capture/upload and backend connectivity first, defer UI polish
- Cloud/AI costs exceed free tiers → cache AI results, monitor usage, rate-limit expensive calls, keep local processing where practical
- Deployment config/database failures → migrations, env-based config, staged checks, backups, health endpoints

## Project Docs

- [`PROJECT.md`](PROJECT.md) — goals, tech stack, success metrics
- [`IMPLEMENTATION.md`](IMPLEMENTATION.md) — architecture and technical decisions
- [`FRONTEND.md`](FRONTEND.md) — frontend design direction and page specs
- [`GEMINI_EXPLAINER.md`](GEMINI_EXPLAINER.md) — spec for the "Why this score?" AI explanation feature
- [`API.md`](API.md) — full API reference
- [`TODO.md`](TODO.md) — full task breakdown by semester
- [`docs/deployment.md`](docs/deployment.md) — deployment runbook (laptop + tunnel, Vercel, Supabase)
- [`CPSC490_Final_Report.pdf`](CPSC490_Final_Report.pdf) — Spring 2026 final report
