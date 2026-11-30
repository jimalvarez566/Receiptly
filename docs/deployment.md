# Deploying Receiptly (class presentation runbook)

This guide takes the team from "runs on my laptop" to a hosted demo:

| Piece    | Host                         | Cost | Config in repo                         |
|----------|------------------------------|------|----------------------------------------|
| Backend  | Render web service (Docker)  | Free | `render.yaml`, `backend/Dockerfile`    |
| Frontend | Vercel (Vite preset)         | Free | `frontend/vercel.json`                 |
| DB/Auth/Storage | Existing Supabase project | Free | (dashboard only)                   |
| Keep-alive | GitHub Actions             | Free | `.github/workflows/keepalive.yml`      |

Placeholders used below — replace them with your own values, and **never
commit real values** to the repo:

- `<project-ref>` — the Supabase project reference (the subdomain of your Supabase URL)
- `<pooler-host>` — the pooler host prefix from the dashboard, e.g. `aws-0-<region>` or `aws-1-<region>`
- `<db-password>` — the database password
- `https://<backend>.onrender.com` — your Render URL
- `https://<frontend>.vercel.app` — your Vercel URL

Do the steps in order: Render first (so you know the backend URL), then
Vercel (so you know the frontend URL), then go back and set `CORS_ORIGINS`
on Render and the Supabase Auth URLs.

---

## 0. Accounts and who has to click what

- **Render** and **Vercel**: sign up with GitHub (free "Hobby"/free plans).
- **The GitHub repo is owned by `jimalvarez566`.** Render and Vercel deploy
  through their GitHub apps, and installing a GitHub app on a repo can only be
  approved by the repo owner, **`jimalvarez566`**. A collaborator with write
  access *cannot* link the repo alone. Pick one:
  1. **Owner deploys** (simplest): the owner creates the Render and Vercel
     projects from their own accounts and invites teammates to them.
  2. **Owner authorizes**: a teammate starts the import, picks "Configure
     GitHub App", and requests access; the owner approves the request on
     GitHub (Settings → Applications / the email GitHub sends).
- **Supabase**: whoever is an owner/admin of the Supabase project copies the
  keys and edits Auth settings.
- **GitHub repo variables** (keep-alive): set by the repo owner (`jimalvarez566`).

---

## 1. Values you need from Supabase

All in the Supabase dashboard for the existing project:

| Variable | Where in Supabase | Goes to |
|----------|-------------------|---------|
| `SUPABASE_URL` | Project Settings → Data API (Project URL), `https://<project-ref>.supabase.co` | Render, Vercel (`VITE_SUPABASE_URL`) |
| `SUPABASE_JWT_SECRET` | Project Settings → JWT Keys (legacy JWT secret) | Render only |
| `SUPABASE_SERVICE_ROLE_KEY` | Project Settings → API Keys → `service_role` (secret) | **Render only** |
| anon / publishable key | Project Settings → API Keys → `anon` (public) | Vercel (`VITE_SUPABASE_ANON_KEY`) |
| Database connection string | **Connect** button (top bar) → Connection string → **Session pooler** | Render (`DATABASE_URL`) |
| Storage bucket | Storage → bucket `receipts` (private) — should already exist | Render (`SUPABASE_STORAGE_BUCKET`) |

### Which database connection string?

Use the **Session pooler** string. It looks like:

```
postgresql://postgres.<project-ref>:<db-password>@<pooler-host>.pooler.supabase.com:5432/postgres
```

and **change the scheme** to `postgresql+asyncpg://` (the backend uses the
asyncpg driver). Copy the pooler host exactly as the dashboard shows it — it
may be `aws-0-<region>` or `aws-1-<region>` depending on the project; don't
retype it from this guide:

```
postgresql+asyncpg://postgres.<project-ref>:<db-password>@<pooler-host>.pooler.supabase.com:5432/postgres
```

Why this one:

- **Direct connection** (`db.<project-ref>.supabase.co:5432`) is **IPv6-only**
  on free projects. Render's free instances (and many laptops/campus networks)
  only have IPv4, so it fails with "network unreachable"/DNS errors.
- **Transaction pooler** (same host, port **6543**) does not support the
  prepared statements asyncpg uses by default, which causes intermittent
  "prepared statement does not exist" errors. Not recommended here.
- **Session pooler** (pooler host, port **5432**) is IPv4 and works with
  asyncpg. The free session pooler has a per-pool **client limit**. The app's
  pool allows up to 10 connections (`pool_size=5`, `max_overflow=5` in
  `backend/app/database.py`), so avoid running many laptops, the hosted app and
  `alembic` against the same project at the same time; if you see "max clients
  reached", stop the extra local backends.

If the password contains special characters (`@`, `:`, `/`, `#`, `%`),
URL-encode them in the string.

---

## 2. Backend on Render

### Option A — Blueprint (uses `render.yaml`)

1. Render dashboard → **New → Blueprint**.
2. Connect the GitHub repo (see section 0 about the owner), branch `main`.
3. Render reads `render.yaml` and shows one service, `receiptly-backend`
   (Docker, free plan, health check `/health`).
4. Fill in the prompted secret values (they are `sync: false`, so nothing is
   stored in git):
   - `DATABASE_URL` — session pooler string with `postgresql+asyncpg://`
   - `DATABASE_URL_DIRECT` — leave empty, or the same string (only used if you
     turn on `RUN_MIGRATIONS`)
   - `SUPABASE_URL`, `SUPABASE_JWT_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`
   - `CORS_ORIGINS` — the Vercel URL, e.g. `https://<frontend>.vercel.app`
     (no trailing slash; comma-separate several). If you don't know it yet,
     put `http://localhost:5173` and update it after step 3.
   - `GEMINI_API_KEY` — optional; leave blank to disable the AI explanation.
   - Pre-set: `SUPABASE_STORAGE_BUCKET=receipts`, `DEBUG=false`,
     `RUN_MIGRATIONS=false`.
5. **Apply**. The first build takes several minutes (it installs Tesseract).

### Option B — manual web service

1. **New → Web Service** → pick the repo.
2. Language/Runtime: **Docker**. Root Directory: `backend`
   (Dockerfile path `./Dockerfile`). Instance type: **Free**.
3. Advanced → Health Check Path: `/health`.
4. Add the same environment variables as in Option A, with `DEBUG=false` and
   `RUN_MIGRATIONS=false`.

### Check it

- `https://<backend>.onrender.com/health` → `{"status":"ok"}` (process is up)
- `https://<backend>.onrender.com/health/db` → `{"status":"ok"}` (database
  reachable). A `503 {"status":"unavailable"}` means the `DATABASE_URL` is
  wrong or Supabase is paused; check the Render logs.

**Never set `DEBUG=true` on Render.**

### Rate limiting behind Render's proxy

Every request reaches the container from Render's proxy, so the TCP peer
address is the same for everyone. The slowapi limits (AI explanation, invite
preview) therefore key on the **rightmost** entry of `X-Forwarded-For`, which
is the address the hosting proxy appends (`backend/app/ratelimit.py`). A
client can only add entries to the *left* of that header, so it can't dodge
the limit by sending a fake one. Uvicorn's `--proxy-headers` is deliberately
**not** used: it trusts the leftmost (client-controlled) entry.

If Render puts more than one internal hop in front of the app, the rightmost
entry may be an internal address, and then all users share one limit
(annoying, not spoofable). **After deploying, verify on Render**: hit the
invite preview from two different networks and check that one user's 429
doesn't block the other. Locally, with no proxy, the limit keys on the direct
peer address.

---

## 3. Frontend on Vercel

1. Vercel → **Add New… → Project** → import the GitHub repo (owner rules from
   section 0 apply).
2. **Root Directory: `frontend`**. Framework Preset: **Vite** (auto-detected;
   leave build command `npm run build` and output `dist` as the defaults).
3. Environment Variables (Production, and Preview if you use previews):
   - `VITE_API_URL` = `https://<backend>.onrender.com` (no trailing slash)
   - `VITE_SUPABASE_URL` = `https://<project-ref>.supabase.co`
   - `VITE_SUPABASE_ANON_KEY` = the **anon/publishable** key.
     **Never** put the `service_role` key in Vercel — every `VITE_` variable
     is baked into public JavaScript that anyone can read.
4. **Deploy**. `frontend/vercel.json` rewrites every path to `index.html`, so
   reloading `/join`, `/receipts/12`, `/team` or `/policies` works instead of
   returning 404.
5. `VITE_*` values are read at **build** time: after changing them, redeploy
   (Deployments → … → Redeploy).

Then go back to Render and set `CORS_ORIGINS` to the Vercel URL (Render
redeploys automatically on env changes).

---

## 4. Supabase Auth URLs

Supabase → **Authentication → URL Configuration**:

- **Site URL**: `https://<frontend>.vercel.app`
- **Redirect URLs**: add `https://<frontend>.vercel.app/**` (keep
  `http://localhost:5173/**` for local development).

Without this, sign-up confirmation emails and password links send people back
to localhost.

---

## 5. Database migrations

The hosted backend does **not** migrate automatically. Run migrations from a
laptop when the schema changes (and once now, if the Supabase database isn't
already at the latest revision):

```bash
cd backend
source .venv/bin/activate
# Session pooler string, postgresql+asyncpg:// scheme. Set it only in this
# shell; don't save it in a committed file.
export DATABASE_URL_DIRECT='postgresql+asyncpg://postgres.<project-ref>:<db-password>@<pooler-host>.pooler.supabase.com:5432/postgres'
alembic current        # see where the database is
alembic upgrade head   # apply pending migrations
```

Alembic uses `DATABASE_URL_DIRECT` when it is set (otherwise `DATABASE_URL`).
Double-check which database you are pointing at before `upgrade`.

**Optional:** set `RUN_MIGRATIONS=true` on Render (and `DATABASE_URL_DIRECT`)
to run `alembic upgrade head` on every container start. Leave it `false`
normally: a failed migration then blocks the app from starting, and two
people deploying at once could race.

---

## 6. Keep-alive (GitHub Actions)

`.github/workflows/keepalive.yml` pings the backend (`/health` and
`/health/db`) and the frontend every 10 minutes. That keeps the Render
instance warm and gives Supabase regular database activity so the free
project isn't paused.

The repo owner (`jimalvarez566`) sets: GitHub repo → **Settings → Secrets and
variables → Actions → Variables tab → New repository variable**:

- `BACKEND_URL` = `https://<backend>.onrender.com`
- `FRONTEND_URL` = `https://<frontend>.vercel.app`

These are plain variables, not secrets. Until `BACKEND_URL` is set the job
is skipped (no runner even starts). Check it under **Actions → keep-alive →
Run workflow**. A red run means the backend was unreachable or the database
check returned 503 after all retries.

Notes:

- **Free instance hours.** Render gives each workspace **750 free instance
  hours per month**. Pinging 24/7 keeps the instance awake ~744 hours a month,
  which uses almost all of it. If the owner's Render workspace runs other free
  services, only turn keep-alive on around the presentation (set
  `BACKEND_URL` a day or two before, delete the variable afterwards).
- GitHub runs schedules only from the default branch (so the workflow must be
  merged into `main`), and scheduled runs can be delayed by several minutes.
- On public repos GitHub **disables scheduled workflows after 60 days with no
  repo activity**. Re-enable it from the Actions tab if that happens.

---

## 7. Free-tier caveats

- **Render free** instances sleep after ~15 minutes without traffic. The next
  request wakes them and takes **about a minute**. They have 512 MB RAM.
- **Supabase free** projects are **paused after about a week of inactivity**;
  a paused project must be restored from the dashboard (takes a few minutes).
  Keep-alive helps, but check the dashboard before presenting.
- **PaddleOCR**: Evan's switch to PaddleOCR (branch `anomaly-detect`) needs
  far more memory than the free 512 MB instance (model loading alone exceeds
  it). If that lands, the backend will need a paid instance or the OCR must
  stay on Tesseract for the hosted demo.

---

## 8. Presentation-day checklist

- [ ] The day before: Supabase dashboard shows the project as **active** (not paused).
- [ ] The day before: run the "Verify the hosted app" checklist below.
- [ ] **10 minutes before**: open `https://<backend>.onrender.com/health/db`
      and wait for `{"status":"ok"}` (wakes Render + checks the DB).
- [ ] Open the Vercel URL and **log in once** with the demo account.
- [ ] Have the demo receipts ready on the presenting laptop.
- [ ] Have the **local fallback** (section 10) ready to start.

---

## 9. Verify the hosted app

- [ ] `/health` and `/health/db` both return `{"status":"ok"}`.
- [ ] Sign up / log in on the Vercel URL (confirmation email links back to Vercel).
- [ ] Create a business.
- [ ] Upload a receipt; it is processed by OCR.
- [ ] Open the receipt: the fraud analysis (score and flags) shows.
- [ ] The receipt image loads (signed Supabase Storage URL).
- [ ] Reload the page on `/receipts/<id>`: no 404.
- [ ] Team: create an invite link, open it in a **private window**, sign up
      as another user, and join the business.
- [ ] Policies: view and edit a rule as an admin.
- [ ] Browser devtools console shows no CORS errors.

---

## 10. Fallback: local app + temporary public tunnel

If the hosted app misbehaves, run everything locally (see the README's Local
Setup) and, if the audience needs a link, expose it with a temporary tunnel,
e.g. Cloudflare's quick tunnels (no account needed):

```bash
# terminal 1 — backend
cd backend && uvicorn app.main:app --port 8000
# terminal 2 — tunnel for the backend; note the https://....trycloudflare.com URL
cloudflared tunnel --url http://localhost:8000
# terminal 3 — frontend, pointed at the backend tunnel
cd frontend && VITE_API_URL=https://<backend-tunnel>.trycloudflare.com npm run dev
# terminal 4 — tunnel for the frontend
cloudflared tunnel --url http://localhost:5173
```

Then:

- add the **frontend tunnel URL** to `CORS_ORIGINS` in `backend/.env` and
  restart the backend;
- the frontend must use the **backend tunnel URL** as `VITE_API_URL` (as above);
- Vite may block the unknown host — if so, run it with
  `npm run dev -- --host` and add the tunnel host to `server.allowedHosts`
  in `vite.config.ts` temporarily (don't commit it);
- add the frontend tunnel URL to Supabase Auth Redirect URLs if you need sign-up
  or invites through the tunnel.

Quick tunnel URLs change every time you restart `cloudflared`.
