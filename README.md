# AssetFlow

Enterprise **asset and resource management**: track physical assets, allocate them to people and departments, book shared resources by time slot, approve transfers, log maintenance and run audits.

Built at the Odoo Hackathon 2026 (React · FastAPI · PostgreSQL), then hardened with a real-database test suite, CI and Docker.

![CI](https://github.com/SamarthJejurkar/asset-management-system/actions/workflows/ci.yml/badge.svg)

## Why it's interesting

The business rules that are easy to get wrong under concurrency are enforced **inside PostgreSQL**, not just in Python:

| Rule | Mechanism |
|---|---|
| No two bookings of the same asset may overlap | `EXCLUDE USING gist (asset_id WITH =, tstzrange(start_time, end_time, '[)') WITH &&)` |
| An asset has at most one active allocation | Partial unique index on `asset_id` `WHERE status = 'ACTIVE'` |
| An allocation targets an employee **or** a department | `CHECK` constraint |
| Assets only move through legal lifecycle states | Single state machine service + status history |

When two people book the same room at the same instant, exactly one succeeds. The other receives **HTTP 409 with the next free slot**. This is verified by tests that release eight threads at once.

## Screenshots

| Overview | Booking clash → 409 with next free slot |
|---|---|
| ![Dashboard](docs/screenshots/dashboard.png) | ![Booking conflict](docs/screenshots/booking-conflict.png) |
| **Assets** | **Reports** |
| ![Assets](docs/screenshots/assets.png) | ![Reports](docs/screenshots/reports.png) |

## Features

- JWT authentication, bcrypt password hashing, four roles (admin, asset manager, department head, employee)
- Assets, categories, departments with status history
- Allocation and return, with automatic closure when an asset is written off
- Time-slot booking with conflict detection and next-slot suggestion
- Multi-step transfer approvals (department head → asset manager)
- Maintenance workflow with notifications
- Audit cycles with per-asset verification
- Reports dashboard (utilisation, idle assets, maintenance frequency) with CSV export
- 62 REST endpoints, interactive docs at `/docs`

## Architecture

```mermaid
flowchart LR
    UI[React + Tailwind] -->|JSON / JWT| R[Routers]
    R --> S[Services<br/>business rules, transactions]
    S --> P[Repositories<br/>SQL only]
    P --> DB[(PostgreSQL<br/>constraints enforce invariants)]
```

`backend/` is split into `routers/` → `services/` → `repositories/` → `models/`, with Pydantic `schemas/`, Alembic `alembic/` migrations and a `seed/` script.

## Quick start

### Docker

```bash
docker compose up --build
docker compose exec api python -m seed.seed_data
# API: http://localhost:8000/docs
```

### Local

```bash
cd backend
cp .env.example .env              # set DATABASE_URL and SECRET_KEY
pip install -r requirements.txt
alembic upgrade head
python -m seed.seed_data          # optional demo data
uvicorn app.main:app --reload

cd ../frontend
npm ci && npm run dev             # http://localhost:5173
# For a deployed API, set VITE_API_URL (see frontend/.env.example)
```

Demo accounts (password `Password@123`): `admin@assetflow.io`, `kabir.singh@assetflow.io` (asset manager), `priya.nair@assetflow.io` (department head), `raj.verma@assetflow.io` (employee).

## Tests

The suite runs against a **real PostgreSQL** database that is built by the Alembic migrations, because the rules under test are PostgreSQL features.

```bash
cd backend
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@localhost:5432/assetflow_test
python -m pytest -q
```

Covered: overlapping and back-to-back bookings, cancelled-slot reuse, concurrent booking and allocation races, the partial unique index, the XOR check constraint, lifecycle transitions, RBAC (401 vs 403), and the reports dashboard. CI runs the backend tests plus frontend lint and build on every push.

## Learning guide

[`docs/LEARNING.md`](docs/LEARNING.md) walks through the design: race conditions, exclusion constraints, partial indexes, transactions, auth, with interview Q&A grounded in this code.

## Configuration

See [`backend/.env.example`](backend/.env.example): `DATABASE_URL`, `SECRET_KEY`, `ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `CORS_ORIGINS`.

## Known limitations

Documented honestly in the learning guide: status pre-checks are check-then-act (only the overlap and duplicate rules are race-proof), no refresh tokens or login rate limiting, and the frontend has no Transfer or Notification pages yet.
