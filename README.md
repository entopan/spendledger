# SpendLedger — Personal Spending Tracker PWA

A mobile-first Progressive Web App (PWA) for tracking personal spending across credit cards and checking accounts (including Zelle, Venmo, and checks), built with **FastAPI + SQLite** and **React + TypeScript + Vite**.

Supports **Plaid Direct** (Sandbox & Production Trial via Hosted Link + `/transactions/sync`), offline **Fake Demo Banks**, **Single-User Password Authentication**, and **encrypted Plaid access tokens at rest**.

## Features

- **Single-User Auth & Security:** Password login hashed with `scrypt`, signed 30-day `HttpOnly; SameSite=Lax; Secure` session cookies, brute-force IP rate limiting (5 failures / 15 min), iCloud Keychain / Face ID autofill support, fail-closed enforcement in production, and Fernet encryption at rest for stored Plaid access tokens.
- **Plaid Hosted Link & Update Mode:** Connects Chase, Amex, Bilt, and other US banks directly via Plaid Hosted Link (no webhooks or public OAuth redirect domain required), preserves up to 24 months of history (`days_requested=730`), and repairs expired logins in place via **Reconnect (Update Mode)** without burning Plaid Trial slots.
- **Zero Extra Per-Call Plaid Fees:** Strictly uses `/transactions/sync` and `/accounts/get` (never `/transactions/refresh` or `/accounts/balance/get`).
- **Original Bank Category Codes & Swipe to Categorize:** Preserves Plaid `personal_finance_category` (`primary` / `detailed`) and computes a `0–100` reliability score; swipe cards **right** (confirm → 100%), **left** (switch to next plausible → 100%), or **down** (rule out both, queue next plausible for later).
- **Expenses by Credit Cards & Checking:** Filter by `All`, `Credit Cards`, or `Checking`, individual account, payment channel (`Card`, `Zelle`, `Venmo`, `Check`, `ACH`), category, or search term. Automatically excludes payroll inflows and credit card bill payments from spending totals.

---

## Deploy to Railway (Auto-Deploy on `git push`)

SpendLedger includes a unified single-container [`Dockerfile`](Dockerfile) and [`railway.toml`](railway.toml) so pushing bug fixes to GitHub automatically rebuilds and updates your live iPhone app while preserving your SQLite database.

1. **Generate your auth & encryption variables** (run once locally or in a shell):
   ```bash
   cd backend
   python3 -m app.security generate-env
   ```
   This outputs `SPENDING_AUTH_REQUIRED`, `SPENDING_AUTH_PASSWORD_HASH`, `SPENDING_SESSION_SECRET`, and `SPENDING_ENCRYPTION_KEY`.
2. **Create a Railway project** from your private GitHub repository. Railway automatically detects `Dockerfile` and `railway.toml`.
3. **Attach a Persistent Volume** to the service mounted at `/app/data` (so your SQLite database survives redeploys).
4. **Add Environment Variables** in Railway → *Variables*:
   ```dotenv
   SPENDING_AUTH_REQUIRED=true
   SPENDING_AUTH_PASSWORD_HASH=scrypt$...
   SPENDING_SESSION_SECRET=...
   SPENDING_ENCRYPTION_KEY=...
   # Optional: require a specific username in addition to your password
   # SPENDING_AUTH_USERNAME=you@example.com

   SPENDING_SYNC_PROVIDER=auto
   SPENDING_PLAID_ENV=production
   SPENDING_PLAID_CLIENT_ID=your_plaid_client_id
   SPENDING_PLAID_SECRET=your_plaid_production_secret
   ```
   *(Before linking real banks in Plaid Production, open [dashboard.plaid.com](https://dashboard.plaid.com/) → **Customize → Link**, select *"Track and manage your finances"*, and click **Publish**.)*
5. **Generate a Railway Public Domain** (automatic HTTPS), open it in **iPhone Safari**, sign in (save to iCloud Keychain for 1-tap Face ID unlock), and tap **Share → Add to Home Screen**.

---

## Run Locally with Docker Compose (Linux or Windows WSL 2)

```bash
cp .env.example .env
# Edit .env with your Plaid & auth variables
docker compose up --build -d
```

Optional private HTTPS access via Tailscale:
```bash
tailscale serve --bg 8080
```

## Running Tests

```bash
cd backend
.venv/bin/pytest -v
```
