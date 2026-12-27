# DOIT AI — Personal Execution Agent

DOIT AI is a personal execution agent powered by Sarvam AI (`sarvam-105b`, `saaras:v4`, `bulbul:v4-flash`, and Sarvam Managed Agents Search). It connects natural-language planning, Mission Mode, web research, documents, tasks, email drafts, calendar scheduling, reminders, goals, and persistent agent memory through one approval-gated execution engine.

## Prerequisites

- Python 3.11+ (tested with Python 3.15 in `.venv`)
- Node.js 20+ and `npm`
- A Sarvam AI API subscription key

## Environment Variables

Configure environment variables in a root `.env` file (never commit `.env` or expose keys in frontend code):

| Variable | Required | Description |
|---|---|---|
| `SARVAM_API_KEY` | Yes | Sarvam AI subscription key used by backend services for LLM planning, STT, TTS, and web research. Set via `.env` locally or the hosting platform's secret manager in production. |
| `DOIT_OWNER_PASSWORD_HASH` | Yes (Prod) | PBKDF2-HMAC-SHA256 owner password hash generated via `.venv/bin/python -m backend.app.services.auth_service`. |
| `DOIT_SESSION_SECRET` | Yes (Prod) | Cryptographic HMAC-SHA256 signing secret (>= 32 characters) for `doit_session` cookies. |
| `DOIT_SESSION_TTL_SECONDS` | No | Session cookie lifetime in seconds (defaults to `86400` / 24 hours). |
| `DOIT_ENV` | No | Set to `production` to enforce strict fail-closed startup validation (`development` by default locally). |
| `DOIT_COOKIE_SECURE` | No | Set to `true` behind HTTPS (default `true` when `DOIT_ENV=production`; cannot be disabled in production). |
| `DOIT_TRUST_PROXY_HEADERS` | No | Set to `true` only when running behind a trusted reverse proxy (e.g. Render, Railway, Nginx/Caddy) so `X-Forwarded-Proto`/`X-Forwarded-For` are honored. |
| `DOIT_ENABLE_API_DOCS` | No | Keep `false` (default) in production so `/docs`, `/redoc`, and `/openapi.json` return `404`. |
| `DATABASE_URL` | No | Optional PostgreSQL connection string (`postgresql://user:password@host/dbname?sslmode=require`). When unset, DOIT AI uses SQLite at `DOIT_DB_PATH`. |
| `DOIT_DB_PATH` | No | Path for the SQLite database file when `DATABASE_URL` is unset (defaults to `backend/doit_ai.db` locally; set to `/data/doit_ai.db` in Docker/cloud volumes). |
| `DOIT_ALLOWED_ORIGINS` | No | Optional comma-separated list of allowed CORS origins when serving the frontend from a separate origin (leave empty when FastAPI serves `frontend/dist` on the same origin; `*` is rejected in production). |
| `PORT` | No | HTTP port Uvicorn listens on in container/platform deployments (defaults to `8000`). |

## Installing Dependencies

```bash
# Backend
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt

# Frontend
npm --prefix frontend install
```

## Development Startup

Start the FastAPI backend and Vite dev server in separate terminals:

```bash
# Terminal 1: Backend API (port 8000)
.venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2: Frontend dev server (port 5173, proxies /api and /health to 8000)
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173`.

## Production Build & Launch

### Local Single-Origin Quick Start (`start.sh` / `stop.sh`)

For reliable local use that stays running after a terminal command exits (so browser refreshes continue working):

```bash
# Start DOIT AI in the background at http://127.0.0.1:8000 (builds frontend/dist if missing)
./start.sh

# View live logs
tail -f doit-ai.log

# Stop only the DOIT AI server started by start.sh
./stop.sh
```

- **If port 8000 is already occupied:** `./start.sh` will refuse to start a duplicate or kill unrelated processes. Inspect what is using port 8000 with `lsof -nP -iTCP:8000 -sTCP:LISTEN` and stop that process before retrying `./start.sh`.
- **Local hosting vs. public deployment:** `./start.sh` binds to `127.0.0.1:8000` for local-only access on your Mac. For public internet hosting, use the Docker setup below (`--host 0.0.0.0`) behind an HTTPS reverse proxy or a persistent-disk cloud host.

### Manual Build & Launch

Build the React + TypeScript bundle and serve both the API and SPA from FastAPI on a single origin:

```bash
# 1. Build production frontend assets into frontend/dist/
npm --prefix frontend run build

# 2. Start production FastAPI server (serves /api/*, /health, /assets/*, and SPA routes)
.venv/bin/uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

In production mode, FastAPI serves `frontend/dist/index.html` for all SPA routes (`/`, `/missions`, `/my-day`, `/tasks`, `/documents`, `/email`, `/research`, `/calendar`, `/reminders`, `/goals`, `/executions`, `/history`, `/settings`), while preserving `404` responses for unknown `/api/*` paths and blocking access to `.db`, `.env`, and `.py` files.

## SQLite Persistence, Backups & Restore

- By default, all tasks, documents, email drafts, research records, calendar events, reminders, memories, goals, workflows, and missions are persisted in `backend/doit_ai.db` (or `DOIT_DB_PATH`, e.g. `/data/doit_ai.db` on a persistent volume).
- `init_db()` creates parent directories if needed, uses `CREATE TABLE IF NOT EXISTS` on startup, and never overwrites or erases existing records.
- Always run with **one Uvicorn worker** (`--workers 1`) when using SQLite to avoid write lock contention.
- **Backup (local):**
  ```bash
  sqlite3 backend/doit_ai.db ".backup 'backend/doit_ai.backup.db'"
  ```
- **Backup (Docker Compose):**
  ```bash
  docker compose exec doit-ai python -c "import sqlite3; src=sqlite3.connect('/data/doit_ai.db'); dst=sqlite3.connect('/tmp/doit_ai.backup.db'); src.backup(dst); dst.close(); src.close()"
  docker compose cp doit-ai:/tmp/doit_ai.backup.db ./doit_ai.backup.db
  ```
- **Restore (while the service is stopped):**
  ```bash
  cp backend/doit_ai.backup.db backend/doit_ai.db
  # Or into the Docker Compose volume:
  docker compose stop doit-ai
  docker compose run --rm --no-deps --entrypoint "" -v "$PWD":/backup doit-ai cp /backup/doit_ai.backup.db /data/doit_ai.db
  docker compose up -d doit-ai
  ```

## Safe SQLite-to-PostgreSQL Migration

To migrate existing SQLite data (`backend/doit_ai.db`) into PostgreSQL (`DATABASE_URL` in `.env` or environment) without modifying the source SQLite database:

```bash
# 1. Back up PostgreSQL before migrating (if target already has data)
pg_dump "$DATABASE_URL" -Fc -f doit_pg_pre_migration.dump

# 2. Preview table counts in dry-run mode (default; makes zero writes)
.venv/bin/python -m backend.app.services.migration_service --sqlite-path backend/doit_ai.db

# 3. Execute migration (prompts to type MIGRATE; refuses non-empty tables by default)
.venv/bin/python -m backend.app.services.migration_service --sqlite-path backend/doit_ai.db --execute

# 4. Safe idempotent resume if only missing records should be inserted (ON CONFLICT DO NOTHING)
.venv/bin/python -m backend.app.services.migration_service --sqlite-path backend/doit_ai.db --execute --resume
```

- **Rollback:** Migrations run in a single PostgreSQL transaction and roll back automatically on any failure or mismatch. If a rollback is needed *after* completion, **do not** run `pg_restore --clean` directly over a live database with post-migration writes; instead, restore `doit_pg_pre_migration.dump` into a **separate** Neon branch or clean target database, verify row counts/integrity, and perform a controlled `DATABASE_URL` cutover (or revert to the untouched `backend/doit_ai.db` with `DATABASE_URL` unset).

## Multi-User Migration & Verification Runbook

Use `backend.app.services.multiuser_migration_service` to transition an existing single-owner database to the multi-user schema (`users` table, `user_id` ownership columns, per-user constraints, and owner backfill).

### 1. Preconditions & Required Configuration

- **Maintenance window:** Pause concurrent writes/deployments while running the migration.
- **Keep public signup disabled:** Ensure `DOIT_ALLOW_SIGNUP=false` (default when `DOIT_ENV=production`) until migration and post-migration verification are complete and signup activation is separately authorized.
- **Database target:** Set `DATABASE_URL` in the environment (or root `.env`) for PostgreSQL (with `sslmode=require`), or omit `--postgres` to target SQLite via `--sqlite-path` / `DOIT_DB_PATH`.
- **Auth secrets configured:** Ensure `DOIT_SESSION_SECRET` (>= 32 characters) and `DOIT_OWNER_PASSWORD_HASH` are configured. Never commit or print real credentials.

### 2. Owner Identity & Password-Hash Requirements

- When unowned legacy rows (`user_id IS NULL`) exist and `users` has no rows, the migration **fails closed** (`MultiUserMigrationError`) unless both `--owner-email` (`DOIT_OWNER_EMAIL`) and `--owner-password-hash` (`DOIT_OWNER_PASSWORD_HASH`) are provided.
- `DOIT_OWNER_EMAIL` is normalized to lowercase (max 254 characters).
- `DOIT_OWNER_PASSWORD_HASH` must be a valid PBKDF2-HMAC-SHA256 hash (`pbkdf2_sha256$<iterations>$<salt>$<digest>`), generated locally via:
  ```bash
  .venv/bin/python -m backend.app.services.auth_service
  ```
- If a single `users` row already exists and `--owner-email` is provided, it must match that user's email. If multiple `users` exist alongside unowned rows, the migration fails closed as ambiguous.

### 3. PostgreSQL Dry-Run Command (Default)

Dry-run is the default (`execute=False`) and rolls back after inspection without writing any changes:

```bash
.venv/bin/python -m backend.app.services.multiuser_migration_service \
  --postgres \
  --owner-email "owner@example.com" \
  --owner-password-hash "$DOIT_OWNER_PASSWORD_HASH"
```

*(If `DOIT_OWNER_EMAIL` and `DOIT_OWNER_PASSWORD_HASH` are already exported or in `.env`, `--owner-email` and `--owner-password-hash` may be omitted.)*

### 4. Interpreting the Dry-Run Output

The CLI prints a summary line:

```text
backend=postgresql dry_run=True already_migrated=False owner_user_id=None
```

- `dry_run=True`: Confirms read-only inspection (`conn.rollback()` executed; zero schema or data writes).
- `already_migrated=False`: Schema upgrade and/or owner backfill is still needed. `already_migrated=True` means `users` exists, all 17 user-owned tables have `user_id`, zero rows have `user_id IS NULL`, and no owner seed is pending.
- `owner_user_id=None`: Expected on a pre-migration database with zero `users` rows when the owner account will be seeded during `--execute`. If `MultiUserMigrationError` is raised instead, resolve the missing owner email/hash or ambiguous `users` state before proceeding.

### 5. Verified-Backup Gate (Required Before Execution)

Taking and verifying a backup is a **separate prerequisite** from running the migration. `migrate_postgres_to_multiuser(..., execute=True)` refuses to run unless `--backup-verified` is passed.

Before executing on PostgreSQL:
1. Create a Neon branch snapshot **and/or** a logical dump:
   ```bash
   pg_dump "$DATABASE_URL" -Fc -f doit_pg_pre_migration.dump
   ```
2. Verify the dump is readable (and test-restore into a separate/disposable target if validating recovery):
   ```bash
   pg_restore --list doit_pg_pre_migration.dump >/dev/null
   ```

*(For SQLite, use `--create-backup` or `--backup-path /path/to/verified.backup.db` with `--execute` instead of `--backup-verified`.)*

### 6. Explicit Execution Command

Only after the dry-run succeeds and the pre-migration backup is verified:

```bash
.venv/bin/python -m backend.app.services.multiuser_migration_service \
  --postgres \
  --owner-email "owner@example.com" \
  --owner-password-hash "$DOIT_OWNER_PASSWORD_HASH" \
  --execute \
  --backup-verified
```

### 7. Expected Schema & Data Changes

Running with `--execute --backup-verified` inside a single PostgreSQL transaction:
- Creates `users` (if missing) along with `idx_users_email` and `idx_users_role_active`.
- Seeds the `owner` account (`role='owner'`, `is_active=1`, `token_version=1`) when `users` is empty and unowned rows or owner credentials are present.
- Adds `user_id INTEGER REFERENCES users(id) ON DELETE CASCADE` to all 17 user-owned tables (`tasks`, `documents`, `document_execution_receipts`, `email_drafts`, `email_execution_receipts`, `research_records`, `research_execution_receipts`, `calendar_events`, `calendar_execution_receipts`, `agent_workflows`, `reminders`, `agent_memories`, `agent_memory_dismissals`, `proactive_settings`, `dismissed_insights`, `agent_goals`, `missions`), backfills `WHERE user_id IS NULL` with `owner_id`, enforces `NOT NULL`, and creates `idx_<table>_user_id`.
- Upgrades single-tenant constraints to per-user scope (`uq_proactive_settings_user_id`, `pk_agent_memory_dismissals_user_key`, `pk_dismissed_insights_user_insight`, `uq_reminders_user_idempotency`, `uq_workflow_steps_workflow_idempotency`).
- Resets `SERIAL` sequences across `users` and all 14 ID-bearing tables via `setval(pg_get_serial_sequence(...))`.
- Verifies exact before/after row counts across all 21 application tables and zero remaining `NULL` `user_id` values before committing.

### 8. Post-Migration Validation Checklist

After `--execute` exits `0`:
1. **Owner user row:** Confirm `SELECT id, email, role, is_active, token_version FROM users WHERE role = 'owner';` returns the single active owner row.
2. **Per-table row counts:** Re-run the dry-run command and confirm `already_migrated=True` and `owner_user_id=<owner_id>`, and verify row counts across all 21 application tables match pre-migration counts.
3. **Zero `NULL` `user_id` values:** Confirm `COUNT(*) WHERE user_id IS NULL` is `0` on all 17 user-owned tables.
4. **Foreign-key integrity:** Confirm all `user_id` values reference existing `users(id)` rows and child step tables (`agent_workflow_steps`, `agent_goal_steps`, `mission_steps`) match valid parent records.
5. **Per-user uniqueness constraints:** Confirm `uq_proactive_settings_user_id`, `pk_agent_memory_dismissals_user_key`, `pk_dismissed_insights_user_insight`, `uq_reminders_user_idempotency`, and `uq_workflow_steps_workflow_idempotency` exist in `pg_constraint`.
6. **Sequence correctness:** Confirm `nextval` / sequence values for `users` and all ID-bearing tables are `>= MAX(id)`.
7. **Owner login & session check:** Verify `/api/auth/status` reports `registration_enabled: false`, sign in via `/api/auth/login` with owner credentials, confirm `/api/auth/me` returns the DB-backed owner identity (`id`, `email`, `role: "owner"`), and verify existing workspace records load.

### 9. Rollback Triggers

Initiate rollback immediately if any of the following occur:
- Row-count mismatch, unexpected `NULL` `user_id` rows, broken foreign keys, missing per-user constraints, or sequence errors.
- Owner login fails, `/api/auth/me` fails to resolve the owner row, or existing workspace data is missing/inaccessible.
- Note: Errors raised *during* `migrate_postgres_to_multiuser(..., execute=True)` roll back the PostgreSQL transaction automatically before commit.

### 10. Safe Restoration & Controlled Cutover

- **Never** run `pg_restore --clean` against a live database that may contain post-migration writes.
- Restore `doit_pg_pre_migration.dump` into a **separate** Neon branch or clean target database (or switch to the pre-migration Neon branch):
  ```bash
  pg_restore --no-owner --no-privileges -d "$RESTORE_DATABASE_URL" doit_pg_pre_migration.dump
  ```
- Verify table row counts and integrity on the restored target.
- Perform a controlled `DATABASE_URL` cutover in the hosting environment, restart the single-worker service (`--workers 1`), and re-verify `/health` and owner authentication.

## Docker Production Deployment

The repository includes a multi-stage `Dockerfile`, `.dockerignore`, `.env.example`, and `docker-compose.yml` that:
- Builds `frontend/dist` with Node 22 and copies only the compiled assets into a `python:3.12-slim` runtime image.
- Runs as a non-root `doit` user with `DOIT_DB_PATH=/data/doit_ai.db`, `--workers 1`, `HEALTHCHECK` on `/health`, and `SIGTERM` forwarding via `exec uvicorn`.
- Excludes `.env`, `.git`, local `.db` files, and test suites from the image.

```bash
# Build and start with Docker Compose (requires SARVAM_API_KEY in environment or .env)
docker compose up -d --build

# Or build and run directly with Docker
docker build -t doit-ai:prod .
docker run -d --name doit-ai -p 8000:8000 \
  -e SARVAM_API_KEY="your_sarvam_api_key_here" \
  -e DOIT_DB_PATH="/data/doit_ai.db" \
  -v doit_data:/data \
  doit-ai:prod
```

## Hosting Compatibility (Persistent SQLite)

| Option | SQLite Persistence | TLS / HTTPS | Notes & Limitations |
|---|---|---|---|
| **Render (Web Service + Persistent Disk)** | Mount a Persistent Disk at `/data` (`DOIT_DB_PATH=/data/doit_ai.db`) | Automatic HTTPS | Single instance only when using a disk; zero-downtime deploys are unavailable while a disk is attached (brief restart during redeploy). |
| **Railway (Service + Volume)** | Attach a Volume at `/data` (`DOIT_DB_PATH=/data/doit_ai.db`) | Automatic HTTPS | Must stay at 1 replica (`--workers 1`); volume-backed services briefly restart on redeploy. |
| **Fly.io (Machines + Volume)** | Attach a Fly Volume at `/data` (`DOIT_DB_PATH=/data/doit_ai.db`) | Automatic HTTPS | Volumes are bound to a specific host/region; keep `min_machines_running = 1` and 1 machine to avoid split-brain SQLite files. |
| **Conventional VPS (Docker Compose + Caddy/Nginx)** | Bind mount or named Docker volume at `/data` | Caddy/Certbot Let's Encrypt HTTPS | Full control, predictable disk I/O, and easy `sqlite3` cron backups; requires manual OS/TLS maintenance. |

**Recommendation:** Use **Render with a Persistent Disk** (or **Railway with a Volume**) for the fastest managed HTTPS + Docker deployment, or a **Conventional VPS with Caddy + Docker Compose** if you want full control over scheduled SQLite backups. Avoid serverless/stateless platforms (e.g., Vercel Functions) without migrating away from local SQLite.

### Render / Railway Production Checklist
- **HTTPS termination & proxy headers:** Render and Railway terminate TLS at their edge proxy and forward `X-Forwarded-Proto: https`. Set `DOIT_ENV=production`, `DOIT_COOKIE_SECURE=true`, and `DOIT_TRUST_PROXY_HEADERS=true` (already set in `Dockerfile`).
- **Single-origin & health check:** Leave `DOIT_ALLOWED_ORIGINS` empty, set Health Check Path to `/health`, and keep replicas/workers at `1` (`--workers 1`) with a persistent volume mounted at `/data` (`DOIT_DB_PATH=/data/doit_ai.db`).
- **Logs:** In container deployments, Uvicorn logs to stdout/stderr for platform log retention; locally, `start.sh` writes to `doit-ai.log` (truncate or rotate periodically if long-running).

## Verification Commands

```bash
# Backend unit & integration tests
.venv/bin/python -m unittest discover -s backend/tests -v

# Frontend unit tests
node --test frontend/tests/exportFormats.test.ts frontend/tests/reminderNotifications.test.ts

# Frontend production build
npm --prefix frontend run build
```

## Troubleshooting

- **`SARVAM_API_KEY is not configured in .env` (HTTP 503):** Verify `.env` exists at the repository root and contains `SARVAM_API_KEY=...`, then restart `uvicorn`.
- **Frontend shows `Offline` / `Backend disconnected`:** Ensure `uvicorn` is running and `/health` returns `{"status": "ok"}`.
- **404 on `/missions` in production:** Run `npm --prefix frontend run build` before starting `uvicorn` so `frontend/dist/index.html` exists.
- **Email sending:** Email sending is intentionally not implemented; DOIT only creates and saves reviewable drafts.
