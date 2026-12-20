# AssetFlow: Learning Guide

Everything you need to **explain, defend and demo** this project in an interview. Every claim here points at real code in this repo. Read it with the code open beside it.

> **How to use this:** do one section a day. After each, close the doc and say the "Interview answer" out loud in your own words. Then answer the "Self-test" questions without looking. If you can't, re-read, don't memorise.

---

## 1. The project in one minute

**AssetFlow** is an enterprise asset and resource management system. An organisation uses it to track physical assets (laptops, projectors, meeting rooms), hand them to employees or departments, let people book shared resources by time slot, move assets between owners with an approval flow, log maintenance, and run audits.

**Stack:** React + Tailwind (frontend), FastAPI (backend), PostgreSQL, SQLAlchemy 2.0 ORM, Alembic migrations, JWT authentication, pytest.

**What makes it more than CRUD:** the hard business rules are enforced **by the database**, so they hold even when requests arrive at the same instant:

| Rule | Enforced by | File |
|---|---|---|
| Nobody can double-book a room | PostgreSQL `EXCLUDE` constraint `ex_no_overlapping_bookings` | `backend/models/booking.py` |
| An asset has at most one active holder | Partial unique index `uq_one_active_allocation_per_asset` | `backend/models/allocation.py` |
| An allocation goes to an employee **or** a department, never both | `CHECK` constraint `ck_allocation_target_xor` | `backend/models/allocation.py` |
| Assets only move through legal states | State machine, one place only | `backend/services/asset_lifecycle_service.py` |

### The 30-second pitch (say this when asked "tell me about this project")

> "AssetFlow is an asset management backend I led at the Odoo hackathon, built with FastAPI and PostgreSQL. It has about 60 REST endpoints with JWT authentication and four roles. The part I'm proudest of is that double bookings and duplicate allocations are prevented inside the database, using an exclusion constraint and a partial unique index, so it stays correct under concurrent requests. When two people book the same room at the same moment, one succeeds and the other gets a 409 with the next free slot. Afterwards I wrote tests that fire eight simultaneous requests at it to prove that."

---

## 2. Architecture

```
React (Vite)  ──HTTP/JSON──▶  FastAPI
                                │
                  Router   ──▶  validation, auth dependency, response shape
                  Service  ──▶  business rules, transaction boundary
                  Repository ─▶ SQL queries only
                                │
                          SQLAlchemy ORM ──▶ PostgreSQL (constraints live here)
```

**Why layers?** Each layer has one job, so each can change or be tested alone. A router never contains business logic; a repository never decides rules. When a rule changes, you know the one file to open.

### Life of a request: `POST /bookings`

1. **Router** (`routers/booking.py`): `get_current_user` reads the `Authorization: Bearer <token>` header, decodes the JWT and loads the user. Pydantic validates the body (`BookingCreate` rejects `end <= start` and past start times).
2. **Service** (`services/booking_service.py`): checks the asset exists, is bookable and is `AVAILABLE`. Builds a `Booking` and **tries to insert it**.
3. **Repository** (`repositories/booking_repository.py`): `db.add(...)` and `flush()`.
4. **PostgreSQL** evaluates the exclusion constraint. If the slot overlaps, it raises an error.
5. **Service** catches `IntegrityError`, `rollback()`s, checks the error names `ex_no_overlapping_bookings` (so it doesn't mislabel other errors), computes the next free slot and raises `ConflictException`.
6. **Exception handler** (`app/main.py`) turns it into a JSON response with HTTP **409**.

### Data model (main tables)

`users` · `departments` · `asset_categories` · `assets` · `asset_status_history` · `asset_allocations` · `asset_transfer_requests` · `bookings` · `maintenance_requests` · `audit_cycles` / `audit_items` · `notifications` · `activity_logs`

Foreign keys use `ON DELETE RESTRICT` where history matters (you can't delete a user who has allocations).

---

## 3. Core concepts

Each concept has the same shape: **problem → idea → where it is in the code → interview answer → self-test.**

### 3.1 Race conditions (TOCTOU)

**Problem.** Two users book Room A, 10:00–11:00, at the same instant. Request A asks "is it free?" and gets *yes*. Request B asks the same and also gets *yes*, because A hasn't saved yet. Both save. The room is double-booked.

This is **TOCTOU**: *time of check* vs *time of use*. The gap between "check" and "save" is where the bug lives, and no amount of Python in that gap fixes it, because both requests pass the check before either writes.

**Idea.** Stop *checking* and start *enforcing*. Let the database refuse the second write.

**In the code.** `BookingService.create_booking` doesn't rely on a "find overlapping bookings" query. It inserts and reacts to the database's refusal.

**Interview answer.**
> "If I check availability in Python and then insert, two simultaneous requests can both see the slot as free before either commits. So I enforce the rule in PostgreSQL with an exclusion constraint. The database rejects the second overlapping insert, and I catch that error and return a 409."

**Self-test.** Why can't a bigger `if` statement in Python fix this? *(Because the race is between two separate requests; each one's `if` ran before the other one's write.)*

### 3.2 Exclusion constraints and range types

```sql
EXCLUDE USING gist (
  asset_id WITH =,
  tstzrange(start_time, end_time, '[)') WITH &&
) WHERE (status != 'CANCELLED')
```

Read it aloud as: *"for the same asset, no two non-cancelled bookings may have overlapping time ranges."*

- `tstzrange(start, end, '[)')` turns two timestamps into one **range** value.
- `&&` is the range **overlap** operator.
- `[)` means **start included, end excluded**. So 10:00–11:00 and 11:00–12:00 do **not** overlap, and back-to-back meetings work. With `[]`, 11:00 would belong to both and wrongly clash.
- `USING gist` is the index type that can answer "do these ranges overlap?" fast.
- `btree_gist` is a PostgreSQL extension that lets one constraint combine a plain `=` on `asset_id` with the range overlap. Without it, `=` isn't available inside a GiST index. The migration runs `CREATE EXTENSION IF NOT EXISTS btree_gist`.
- `WHERE status != 'CANCELLED'` makes the constraint **partial**: cancelled bookings free their slot.

**How concurrency is handled.** When two transactions insert conflicting rows, Postgres makes the second wait for the first to finish. If the first commits, the second fails with the constraint violation; if the first rolls back, the second succeeds. Exactly one wins.

**Self-test.** What happens to a booking 11:00–12:00 next to an existing 10:00–11:00 one? *(Allowed, thanks to `[)`.)* Which test proves it? `test_back_to_back_bookings_are_allowed`.

### 3.3 Partial unique index

```python
Index("uq_one_active_allocation_per_asset", "asset_id",
      unique=True, postgresql_where=text("status = 'ACTIVE'"))
```

**Problem.** An asset has many allocation rows over its life (allocated, returned, allocated again). History must be kept. But only **one** row may be ACTIVE at a time.

**Why not a plain unique index on `asset_id`?** It would forbid *any* two rows with the same `asset_id`. A laptop returned by Ravi (row 1, RETURNED) could never be given to Priya (row 2), because both rows have `asset_id = 7`.

**Partial** means "apply the uniqueness rule only to rows matching a condition". Here only ACTIVE rows count, so returned rows pile up as history while the database still refuses a second active holder, even under concurrent requests.

**Interview answer.**
> "Returned allocations stay as history rows, so a plain unique index on asset_id would block re-allocating the asset. I used a partial unique index on asset_id where status is ACTIVE. That enforces one active allocation per asset in the database, even under concurrency."

**Self-test.** Tests: `test_asset_can_be_reallocated_after_return` (history preserved) and `test_concurrent_allocations_only_one_wins`.

### 3.4 CHECK constraints, foreign keys

- `ck_allocation_target_xor`: `(employee_id IS NOT NULL AND department_id IS NULL) OR (employee_id IS NULL AND department_id IS NOT NULL)`. An allocation has exactly one target. Rules like this belong in the schema so no code path can break them.
- `ck_booking_end_after_start`: `end_time > start_time`.
- `ON DELETE RESTRICT`: the database refuses to delete a row other rows depend on. `SET NULL` is used where the link is optional (a booking's department).

### 3.5 Transactions, ACID, flush / commit / rollback

A **transaction** is a group of changes that succeed or fail together.

| Call | Meaning |
|---|---|
| `flush()` | Send the pending SQL **now** and run constraint checks, but keep the transaction **open** (still undoable). |
| `commit()` | Make everything permanent. |
| `rollback()` | Discard everything since the last commit and reset the session. |

**Why `flush()` first?** In `AllocationService.create_allocation` the new row is flushed so a unique-index violation surfaces *inside the `try` block*, where it can be handled. Only after everything succeeds does the single commit happen (inside `AssetLifecycleService.transition`, so the status change and its history row commit **atomically**).

**Why `rollback()` after `IntegrityError`?** A failed statement leaves the transaction in an aborted state; the session can't be used until it is rolled back.

**ACID with AssetFlow examples**

- **A**tomicity: allocating an asset changes the allocation row *and* the asset status. Both happen or neither does.
- **C**onsistency: constraints always hold. No committed state has overlapping bookings.
- **I**solation: concurrent transactions don't corrupt each other. Two simultaneous bookings can't both succeed.
- **D**urability: once committed, data survives a crash.

**Isolation levels.** PostgreSQL's default is **READ COMMITTED**: each statement sees only data committed before it started, so *dirty reads* are impossible. *Non-repeatable reads* and *phantoms* are possible at this level; REPEATABLE READ and SERIALIZABLE prevent more of them at the cost of retries. AssetFlow doesn't need a higher level because the constraints, not read-then-write logic, guard the invariants.

### 3.6 HTTP status codes used

| Code | Meaning | Where |
|---|---|---|
| 201 | Created | POST create endpoints |
| 401 | Not authenticated (missing/invalid/expired token, inactive user) | `get_current_user` |
| 403 | Authenticated but not allowed (wrong role) | `require_role` |
| 404 | Doesn't exist | `NotFoundException` |
| **409** | Request is valid but **conflicts with current state** (slot taken, asset already allocated) | `ConflictException` |
| 422 | Well-formed but invalid content (Pydantic validation, illegal state transition) | `ValidationException`, FastAPI |

**401 vs 403:** 401 = "I don't know who you are". 403 = "I know who you are, and you may not do this."
**409 vs 422:** 422 = the request itself is invalid. 409 = the request is fine, but the *world* is in a state that prevents it.

### 3.7 Authentication, hashing, RBAC

- **Passwords** are hashed with **bcrypt** (`core/security.py`, via passlib). bcrypt is deliberately slow and salts every hash, so stolen hashes are expensive to crack and identical passwords produce different hashes. Never store plain text; never use a fast hash like plain SHA-256.
- **JWT**: `header.payload.signature`. The payload carries `sub` (user id), `role` and `exp`. The signature (HS256 with `SECRET_KEY`) proves the server issued it and nobody edited it. The payload is **encoded, not encrypted**: never put secrets in it.
- **Per-request check**: `get_current_user` decodes the token **and loads the user from the database**, rejecting inactive users. Consequence: deactivating someone takes effect immediately, even though JWTs are normally stateless. (`test_deactivating_a_user_invalidates_their_existing_token`.)
- **RBAC**: `require_role(*roles)` returns a dependency that checks `current_user.role`. Four roles: `admin`, `asset_manager`, `department_head`, `employee`.
- **Registration** always creates an `employee`; role is never accepted from the client (`test_register_always_creates_an_employee_even_if_role_is_sent`).

**Stolen token?** It works until it expires. Mitigations: short expiry, refresh tokens, HTTPS, httpOnly cookies. This project keeps the token in `localStorage` for simplicity, which is readable by any XSS bug. Know that trade-off.

### 3.8 The asset state machine

`AssetLifecycleService` is the **only** code allowed to change `Asset.status`. It holds an explicit table of legal transitions (e.g. `DISPOSED` has none; `AVAILABLE → DISPOSED` is illegal, you must retire first) and writes a row to `asset_status_history` for every change.

**Why centralise it?** One place to read, test and audit; no module can silently invent an illegal transition.

**Write-off closes the allocation.** If an allocated asset becomes LOST/RETIRED/DISPOSED, its ACTIVE allocation is closed in the same transaction. (This was a documented gap; fixed and tested in `test_writing_off_an_allocated_asset_closes_its_allocation`.)

### 3.9 Workflows

- **Transfers** (`transfer_service.py`): requested → department head approves → asset manager approves → completed. Completion closes the old allocation and opens a new one **in one transaction**, and the asset stays ALLOCATED throughout. Only the holder changes.
- **Maintenance**: pending → approved (asset goes `UNDER_MAINTENANCE`) → technician assigned → in progress → resolved (the resolver chooses the asset's resulting status, e.g. available, allocated, or a write-off). Every step creates a notification for the requester.
- **Audit cycles**: planned → in progress (items generated) → each item verified / missing / damaged → closed with a summary.

### 3.10 SQLAlchemy, Alembic, N+1

- **ORM vs raw SQL:** the ORM maps tables to Python classes (productive, type-safe); raw SQL is sometimes clearer for complex reports. Constraints like `EXCLUDE` are declared in `__table_args__`.
- **Session:** one per request (`get_db` dependency), always closed in `finally`.
- **Alembic** records schema changes as versioned migrations (`alembic upgrade head`), so every environment, including CI, builds the identical schema. The tests build the database through Alembic on purpose, so they prove the migrations create the constraints.
- **N+1 problem:** loading a list, then lazily firing one extra query per row. Relationships here use the default lazy loading; the list endpoints return Pydantic schemas that expose only column values, so they don't trigger lazy loads. If a response ever embedded related objects, you'd fix it with `selectinload`/`joinedload`.

### 3.11 Testing

Located in `backend/tests/`. Highlights:

- **Real PostgreSQL, not mocks**, because the key rules *are* PostgreSQL features. SQLite can't express them.
- **Race tests**: eight threads, a `threading.Barrier` releases them at the same instant, then the test asserts **exactly one succeeds** and the rest get a conflict.
- **Constraint tests bypass the service layer** and insert directly to prove the *database* enforces the rule, not just Python.
- **Mutation proof:** when the constraints were dropped from a test database, four tests failed and real double bookings appeared. That is what shows the tests guard the rules.

Run them: `cd backend && TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@localhost:5432/assetflow_test python -m pytest -q`

---

## 4. Bugs found and fixed (good interview stories)

A "tell me about a bug you found" answer should be specific. These all happened:

1. **The 409 with a suggested slot crashed with a 500.** The conflict detail contained raw `datetime` objects that JSON can't encode. Found by writing the test for the exact behaviour the resume claims. Fix: `model_dump(mode="json")`.
2. **"Already allocated" returned 422 instead of 409** in the normal sequential case, because a status pre-check ran first. The 409-with-holder path only appeared during a true race. Fix: look up the active holder first and raise the same 409.
3. **A regression I introduced and caught.** I replaced `datetime.utcnow()` (naive) with timezone-aware UTC, which broke the reports page (`can't subtract offset-naive and offset-aware datetimes`). I caught it by smoke-testing every GET endpoint against a seeded server, fixed it with one `_as_utc()` helper, and added a regression test. Lesson: unit tests alone didn't cover that path.
4. **Seeded users couldn't log in**: the seed script stored a placeholder string as the password hash. Fix: a real bcrypt hash and a documented demo password.
5. **`requirements.txt` was UTF-16**, so `pip install -r` failed on a fresh clone.
6. **A known gap closed:** written-off assets kept an ACTIVE allocation. Now closed atomically.

---

## 5. Resume claims → evidence

| Resume line | Evidence in this repo |
|---|---|
| "60+ REST endpoints" | 62 route decorators across 12 routers in `backend/routers/`. |
| "JWT authentication and role-based access for four roles" | `core/security.py`, `dependencies/auth.py`, `RoleEnum`; tests in `test_auth_rbac.py`. |
| "Prevented overlapping bookings … using PostgreSQL exclusion constraints" | `ex_no_overlapping_bookings` in `models/booking.py` and the first Alembic migration; `test_booking_overlap.py`. |
| "… and duplicate allocations using a partial unique index" | `uq_one_active_allocation_per_asset`; `test_allocation.py`. |
| "returns 409 conflicts with the next available slot" | `BookingService._suggest_next_slot`; `test_overlapping_booking_returns_409_with_suggested_slot`. |

---

## 6. Honest limitations (so you can answer "what would you improve?")

Knowing your project's weak points is a strength in an interview.

- **Only the overlap/duplicate rules are race-proof.** Pre-checks like "asset must be AVAILABLE" are still check-then-act. The fix is a row lock (`SELECT … FOR UPDATE`) or optimistic locking with a version column.
- **The suggested next slot is a hint.** It is computed after the failed insert and could be taken by the time the user clicks it.
- **Tokens:** no refresh tokens or revocation list; the token lives in `localStorage` (XSS-readable). Better: short-lived access token plus httpOnly refresh cookie.
- **No rate limiting** on `/auth/login` (brute-force risk).
- **Reports** are open to every authenticated role; arguably they should be limited to managers.
- **Business-rule violations return 422** (`ValidationException`). Some, like "asset not bookable", could be 409 or 400. Changing it means updating the frontend.
- **Offset pagination** (`skip`/`limit`) gets slow on very large tables; keyset pagination scales better.
- **Frontend** has no pages yet for Transfers and Notifications even though the API supports them.
- An early Alembic migration named `check` is empty (left over from autogenerate).
- The frontend's route guard only hides pages; the **backend** is what actually enforces roles. (That's correct design, but be ready to say so.)

---

## 7. Interview Q&A bank

Short model answers. Make them yours.

**1. Why enforce rules in the database instead of Python?**
Because the database is the only component that sees every write. Application checks can race; a constraint cannot. Python checks still help for friendly error messages.

**2. What is a race condition? Give an example from your project.**
Two requests interleave so the result depends on timing. Two users booking the same room: both read "free", both write.

**3. Explain `[)` in your constraint.**
Start inclusive, end exclusive, so a booking ending at 11:00 and one starting at 11:00 don't overlap.

**4. Why `btree_gist`?**
To combine equality on `asset_id` and range overlap in one GiST-backed exclusion constraint.

**5. Partial unique index vs unique constraint?**
A partial index applies only to rows matching a `WHERE`. Needed so returned allocations (history) don't block reuse of the asset.

**6. `flush` vs `commit`?**
Flush sends SQL and checks constraints inside the open transaction; commit makes it permanent.

**7. Why rollback after `IntegrityError`?**
The transaction is aborted; rollback resets the session so it can be reused.

**8. What does ACID stand for? Example?**
Atomicity (status change + history together), Consistency (constraints hold), Isolation (concurrent bookings don't corrupt each other), Durability (committed data survives a crash).

**9. Default isolation level in PostgreSQL?**
READ COMMITTED. Prevents dirty reads; allows non-repeatable reads and phantoms.

**10. 401 vs 403?**
401 unauthenticated; 403 authenticated but not permitted.

**11. 409 vs 400 vs 422?**
400 malformed, 422 well-formed but invalid, 409 valid but conflicts with current state.

**12. How does JWT authentication work?**
Login returns a signed token containing the user id and expiry. The client sends it as a Bearer header; the server verifies the signature and expiry, then loads the user.

**13. Why bcrypt and not SHA-256?**
bcrypt is slow by design and salted, which makes brute-forcing leaked hashes expensive. SHA-256 is fast, which is the wrong property for passwords.

**14. How does `require_role` work?**
It's a function returning a FastAPI dependency (a closure over the allowed roles) that checks the current user's role and raises 403 otherwise.

**15. What's dependency injection in FastAPI?**
Functions declared with `Depends(...)` are called by the framework per request and their results passed in. That's how the DB session and current user get into endpoints, and it makes them easy to override in tests.

**16. Why layered architecture?**
Separation of concerns: routers handle HTTP, services hold rules and transactions, repositories hold queries. Easier to test and change.

**17. What is Alembic?**
A migration tool: versioned, repeatable schema changes, so every environment gets the same schema.

**18. What is the N+1 query problem?**
One query for a list plus one per row for related data. Fix with eager loading (`selectinload`/`joinedload`) or a join.

**19. How did you test concurrency?**
Eight threads, each with its own DB session, released together by a `Barrier`, all booking the same slot. The assertion is exactly one success and seven conflicts. Dropping the constraint makes it fail.

**20. Why not use SQLite for tests?**
SQLite has no exclusion constraints or partial-index-with-range semantics; tests would pass while proving nothing.

**21. What happens when an asset is lost while allocated?**
The lifecycle service moves it to LOST and, in the same transaction, closes the active allocation so the data stays consistent.

**22. What would you do if the system had millions of bookings?**
Index review (the GiST index already supports overlap queries), keyset pagination, partitioning old bookings, caching read-heavy reports.

**23. How would you make the status pre-check race-proof?**
`SELECT … FOR UPDATE` on the asset row inside the transaction, or a version column with optimistic locking.

**24. Tell me about a bug you found.**
See section 4. Pick the 500-on-409 one, or the regression I introduced and caught.

**25. Your role on the team?**
Backend lead: authentication, RBAC and the service/repository layers. Teammates handled the database models, the UI and integration/testing. (Adjust this to describe exactly what *you* wrote, and be ready to open the files you name.)

---

## 8. Run it yourself

```bash
# 1. Database + API with Docker
docker compose up --build
docker compose exec api python -m seed.seed_data   # demo data

# 2. Or locally
cd backend
cp .env.example .env            # edit DATABASE_URL / SECRET_KEY
pip install -r requirements.txt
alembic upgrade head
python -m seed.seed_data
uvicorn app.main:app --reload   # http://localhost:8000/docs

cd ../frontend && npm ci && npm run dev   # http://localhost:5173
```

Demo logins (password `Password@123`): `admin@assetflow.io`, `kabir.singh@assetflow.io` (asset manager), `priya.nair@assetflow.io` (department head), `raj.verma@assetflow.io` (employee).

**Demo script (2 minutes):** log in as the asset manager → show the Overview dashboard → on Booking, try Room A1 at the same time as the seeded "Design review" → the form shows the conflict and the next free slot → show `ex_no_overlapping_bookings` in `\d bookings` → run `pytest -k concurrent` and show eight threads producing one winner.

---

## 9. Glossary

- **Constraint:** a rule the database enforces on every write.
- **Idempotent:** doing it twice has the same effect as once.
- **Index:** a data structure that speeds up lookups at the cost of slower writes.
- **GiST:** a flexible index type used for ranges and geometry.
- **Isolation:** how much concurrent transactions can see of each other.
- **Migration:** a versioned change to the database schema.
- **ORM:** maps database rows to objects.
- **Repository:** a class that contains database queries for one entity.
- **TOCTOU:** time-of-check vs time-of-use race.
- **State machine:** a fixed set of states and the only legal moves between them.

---

## 10. Self-test checklist

Tick only when you can answer aloud in two minutes, without notes.

- [ ] Explain the double-booking race with two users.
- [ ] Read `ex_no_overlapping_bookings` line by line.
- [ ] Explain why the allocation index is partial.
- [ ] Draw the life of `POST /bookings`.
- [ ] Define the four ACID letters with an example.
- [ ] State PostgreSQL's default isolation level and what it allows.
- [ ] Explain 401 / 403 / 409 / 422.
- [ ] Explain JWT, bcrypt and `require_role`.
- [ ] Explain `flush` / `commit` / `rollback`.
- [ ] Describe how the concurrency test works and why it isn't a mock.
- [ ] Name three limitations and how you'd fix them.
