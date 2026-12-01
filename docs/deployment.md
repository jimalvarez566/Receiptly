# Presentation setup: laptop + tunnel + Vercel

For the class presentation there is **no hosted backend**. The backend runs on
a team member's laptop and is shared through a temporary public Cloudflare
quick tunnel. The frontend is hosted on Vercel and calls the backend through
the tunnel URL. Supabase (database, auth, storage) is already hosted.

Placeholders used below — replace them with your own values, and **never
commit real values** (keys, project refs, passwords, URLs) to the repo:

- `<project-ref>` — the Supabase project reference (the subdomain of your Supabase URL)
- `<pooler-host>` — the pooler host prefix from the dashboard, e.g. `aws-0-<region>` or `aws-1-<region>`
- `<db-password>` — the database password
- `https://<tunnel>.trycloudflare.com` — the URL `cloudflared` prints
- `https://<frontend>.vercel.app` — your Vercel URL

---

## 1. What runs where

```
 browser
   |
   v
 Vercel (React frontend, static build)
   |  API calls to VITE_API_URL
   v
 Cloudflare quick tunnel  https://<tunnel>.trycloudflare.com
   |  (cloudflared on the laptop, connects out to Cloudflare)
   v
 Laptop: FastAPI backend + PaddleOCR   http://localhost:8000
   |
   v
 Supabase: Postgres + Auth + Storage
```

The browser also talks to Supabase directly for sign-in (using the anon key).
Everything that needs the laptop (uploads, OCR, fraud analysis, team and policy
APIs) stops working if the laptop or the tunnel is down.

---

## 2. One-time laptop setup

The laptop that will run the demo needs all of this done **at least a day
before** the presentation.

### 2.1 Python environment

Python 3.11, 3.12 or 3.13.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

PaddleOCR/Paddle is large: about **1.3 GB on disk** for the packages, plus
about 30 MB of models that are downloaded the **first time a receipt is
processed**. Free up disk space first, and process one receipt while you have
good internet so the models are cached before the demo. PaddleOCR peaks at
around 1 GB of RAM, which is fine on a laptop.

### 2.2 Backend `.env`

```bash
cp .env.example .env     # inside backend/
```

Fill in the values (the `.env` file is git-ignored; never commit it):

| Variable | Where it comes from |
|----------|---------------------|
| `DATABASE_URL`, `DATABASE_URL_DIRECT` | Supabase **Connect** button → Connection string → **Session pooler**, see below |
| `SUPABASE_URL` | Project Settings → Data API (Project URL), `https://<project-ref>.supabase.co` |
| `SUPABASE_JWT_SECRET` | Project Settings → JWT Keys (legacy JWT secret) |
| `SUPABASE_SERVICE_ROLE_KEY` | Project Settings → API Keys → `service_role` (secret). Backend only; never in the frontend |
| `SUPABASE_STORAGE_BUCKET` | `receipts` (private bucket, should already exist) |
| `DEBUG` | `false` |
| `SECRET_KEY` | any long random string |
| `CORS_ORIGINS` | comma-separated: the Vercel URL **and** `http://localhost:5173`, e.g. `https://<frontend>.vercel.app,http://localhost:5173` |

Restart the backend after any `.env` edit.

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

Use the same string for `DATABASE_URL` and `DATABASE_URL_DIRECT`.

Why this one:

- **Direct connection** (`db.<project-ref>.supabase.co:5432`) is **IPv6-only**
  on free projects. Many laptops and campus networks only have IPv4, so it
  fails with "network unreachable"/DNS errors.
- **Transaction pooler** (same host, port **6543**) does not support the
  prepared statements asyncpg uses by default, which causes intermittent
  "prepared statement does not exist" errors. Not recommended here.
- **Session pooler** (pooler host, port **5432**) is IPv4 and works with
  asyncpg. The free session pooler has a per-pool **client limit**. The app's
  pool allows up to 10 connections (`pool_size=5`, `max_overflow=5` in
  `backend/app/database.py`), so avoid running several backends and `alembic`
  against the same project at the same time; if you see "max clients
  reached", stop the extra local backends.

If the password contains special characters (`@`, `:`, `/`, `#`, `%`),
URL-encode them in the string.

### 2.3 Database migrations

Run migrations from the laptop (once now, and again whenever the schema
changes). Alembic uses `DATABASE_URL_DIRECT` when set, otherwise
`DATABASE_URL`. Double-check which database your `.env` points at first.

```bash
cd backend
source .venv/bin/activate
alembic current        # see where the database is
alembic upgrade head   # apply pending migrations
```

The backend never migrates automatically.

### 2.4 Start the backend

```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Check it: <http://localhost:8000/health> should return ok, and
<http://localhost:8000/health/db> should return `{"status":"ok"}` (it runs a
trivial query against Supabase; a 503 means the database is unreachable).

You do not need `--no-proxy-headers` locally. Uvicorn's default only trusts
proxy headers from `127.0.0.1`, which is where `cloudflared` connects from.
The rate limiter does not depend on that setting: it reads the
`X-Forwarded-For` header itself and keys on the **rightmost** entry, which is
the address the tunnel/proxy appended (`backend/app/ratelimit.py`). A client
can only add entries to the left, so it cannot dodge the limit with a fake
header. Without the header (direct local access) it keys on the peer address.

### 2.5 Install and start the tunnel

```bash
brew install cloudflared
cloudflared tunnel --url http://localhost:8000
```

No account is needed. After a few seconds it prints a line like
`https://<tunnel>.trycloudflare.com`. Copy that URL; it is your backend's
public address. Test it: open `https://<tunnel>.trycloudflare.com/health/db`
from your phone (on cellular) to prove it works from outside your Wi-Fi.

**The URL changes every time you restart the tunnel.** Keep the tunnel
terminal open for the whole presentation.

### 2.6 Keep the laptop awake

- Plugged in to power, on reliable Wi-Fi (or Ethernet).
- Prevent sleep: run `caffeinate -dimsu` in another terminal (leave it
  running), or set System Settings → Displays/Battery → prevent automatic
  sleeping when the display is off. Also disable the screensaver lock if you
  will walk away.
- Close other heavy apps; PaddleOCR peaks around 1 GB of RAM.

---

## 3. Vercel (frontend)

**Who has to click:** the repo owner (`jimalvarez566`) must authorize the
Vercel GitHub app / import the repo. A collaborator with write access cannot
link it alone. Alternatives: the owner deploys from their own Vercel account,
or someone forks the repo and deploys the fork.

1. Vercel → **Add New… → Project** → import the GitHub repo.
2. **Root Directory: `frontend`**. Framework Preset: **Vite** (auto-detected;
   leave build command `npm run build` and output `dist` as the defaults).
3. Environment Variables (Production, and Preview if you use previews):
   - `VITE_API_URL` = the tunnel URL, `https://<tunnel>.trycloudflare.com`
     (no trailing slash)
   - `VITE_SUPABASE_URL` = `https://<project-ref>.supabase.co`
   - `VITE_SUPABASE_ANON_KEY` = the **anon/publishable** key only.
     **Never** put the `service_role` key in Vercel — every `VITE_` variable
     is baked into public JavaScript that anyone can read.
4. **Deploy**. `frontend/vercel.json` rewrites every path to `index.html`, so
   reloading `/join`, `/receipts/12`, `/team` or `/policies` works instead of
   returning 404.

**`VITE_*` values are baked in at build time.** Every time the tunnel URL
changes you must update `VITE_API_URL` on Vercel and **redeploy** (Deployments
→ … → Redeploy; takes a couple of minutes). Update `CORS_ORIGINS` in the
backend `.env` (and restart the backend) only if the **Vercel URL** changed,
not when the tunnel URL changes.

Ways to avoid a changing URL (not verified by us — check current terms and
limits before relying on them):

- A Cloudflare **named tunnel**: free, but needs a domain you control.
- Another tunnel service that offers a fixed address.

---

## 4. Supabase Auth URLs

Supabase → **Authentication → URL Configuration**:

- **Site URL**: `https://<frontend>.vercel.app`
- **Redirect URLs**: add `https://<frontend>.vercel.app/**` (keep
  `http://localhost:5173/**` for local development).

Without this, sign-up confirmation emails and password links send people back
to localhost.

---

## 5. Presentation-day checklist

Do these in order. Rough times in brackets.

1. **The day before:** open the Supabase dashboard; if the project is paused,
   restore it (can take a few minutes). Process one receipt so the OCR models
   are cached. Run through section 7 once end to end.
2. **One hour before** — laptop: plug in, connect to reliable Wi-Fi, start
   `caffeinate -dimsu`, activate the venv, start the backend (section 2.4)
   [1 min]. Check `http://localhost:8000/health/db`.
3. Start the tunnel (section 2.5) and copy the printed URL [under 1 min].
4. Set `VITE_API_URL` on Vercel to that URL and **redeploy** [2–3 min]. Wait for
   the deployment to finish.
5. Run the verification checklist (section 7) against the Vercel URL [5 min].
6. **If the tunnel URL changes mid-demo** (tunnel restarted, laptop
   reconnected): repeat steps 3–4. The frontend is broken until the redeploy
   finishes, so switch to the backup (below) and talk over it, or use the
   local fallback (section 6) which needs no redeploy.
7. **Who holds the laptop:** one named person owns it and the terminals
   (backend, tunnel, caffeinate). Don't close the lid, don't switch networks,
   don't reboot. Everyone else uses their own devices as clients.
8. **Backup:** record a screen recording of the full flow (login, upload,
   fraud analysis, team invite, policies) and keep screenshots of each key
   screen, saved on a second device and printed or in the slides, so the demo
   can continue if the network fails.

---

## 6. Fallback: no Vercel

Run both frontend and backend on the laptop. Nothing depends on the tunnel or
a redeploy.

```bash
# terminal 1 — backend (section 2.4)
cd backend && source .venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8000

# terminal 2 — frontend, pointed at the local backend
cd frontend
# in frontend/.env.local: VITE_API_URL=http://localhost:8000 plus the two VITE_SUPABASE_* values
npm install
npm run dev -- --host
# opens at http://localhost:5173 (the --host flag also prints a LAN address)
```

`http://localhost:5173` is already in `CORS_ORIGINS` (section 2.2). To let
other people try it, either have them join the same Wi-Fi and use the printed
LAN address (add that origin to `CORS_ORIGINS` and restart the backend), or
start a **second tunnel** for the frontend: `cloudflared tunnel --url
http://localhost:5173`, and add its URL to `CORS_ORIGINS` and to the Supabase
Auth Redirect URLs.

---

## 7. Verify the hosted frontend

Open the Vercel URL and check:

- [ ] Log in (and the page survives a browser reload on a deep link like `/receipts/12`)
- [ ] Create a business
- [ ] Upload a receipt; OCR fields appear (the first one is slower while models load)
- [ ] Fraud analysis / flags show on the receipt
- [ ] The receipt image is visible
- [ ] Team: create an invite and open the invite link in a **private window**
- [ ] Policies page loads and a rule can be edited
- [ ] `GET https://<tunnel>.trycloudflare.com/health/db` returns `{"status":"ok"}`

If the browser console shows CORS errors, `CORS_ORIGINS` doesn't list the
exact Vercel origin (scheme and host, no trailing slash); fix it and restart
the backend. If requests go to an old tunnel URL, `VITE_API_URL` wasn't
updated or the redeploy hasn't finished.

---

## 8. What stops working, and Supabase pausing

- **Laptop sleeps, loses Wi-Fi, or the backend/tunnel terminal is closed:**
  the Vercel site still loads, but sign-in works only for Supabase itself and
  every backend call (uploads, receipts, team, policies) fails. A restarted
  tunnel gets a new URL, so you must update `VITE_API_URL` and redeploy.
- **Supabase free projects pause after about a week of inactivity.** There is
  no keep-alive job any more, so unpause the project before the demo and open
  the dashboard a day before. While paused, `/health/db` returns 503 and
  nothing works.
- The tunnel is a quick, temporary tunnel with no uptime guarantee.

---

## 9. If you host the backend later

Not needed for the presentation. If the backend moves to a hosting service:

- It needs **at least 2 GB RAM** because of PaddleOCR (about 1 GB peak plus the
  app). Render's free tier (512 MB) is too small; its 2 GB paid plan is about
  $25/month. Fly.io's 2 GB shared-cpu machine was the cheapest always-on fit
  found (about $13.39/month in December 2026; verify current pricing).
- You need a Dockerfile. `tesseract` is **not** needed (the app uses
  PaddleOCR), but the image needs the system libraries OpenCV/Paddle load
  (`libgl1`, `libglib2.0-0`, `libgomp1`) and should download the OCR models at
  build time so the first receipt isn't slow.
- Use the session pooler string (section 2.2) because most hosts are IPv4-only.
- Re-verify the rate-limit key behind the real proxy: hit the invite preview
  from two networks and check that one user's 429 doesn't block the other
  (more than one internal hop makes the limit shared).
- Add a keep-alive ping to `/health/db` if you want to avoid Supabase pausing.
- The old `Dockerfile`, `docker-entrypoint.sh`, `render.yaml` and the keep-alive
  workflow are in the git history of this branch, before the commit "chore:
  remove the Render/Docker deployment files". They were written for Tesseract
  and need updating for PaddleOCR.
