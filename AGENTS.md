# AGENTS.md — CORE

FastAPI + PostgreSQL + SQLAlchemy banking core. `docs/requirements.md` is the authoritative V1 spec (EUR-only wallets in integer cents, double-entry ledger, idempotency, reversals; FORGE is a separate future service); `README.md` is only a one-line summary. Read the spec before implementing features.

## Setup and commands

- Python 3.12 venv at `.venv`; dependencies pinned in `requirements.txt`. There is no `pyproject.toml` or installed package, so invoke tools from the repo root as `.venv/bin/python -m <tool>` or `.venv/bin/<tool>`.
- Config is loaded from `.env` by pydantic-settings in `app/core/config.py`. `.env` is gitignored; create it from `.env.example`. The example's database URL matches `docker-compose.yml` (Postgres host port **5442**, user `core_user`, db `core_db`); set `JWT_SECRET_KEY` to a random secret of at least 32 characters.
- Dev services: `docker compose up -d db redis` (Postgres 16 on host port 5442 and Redis 7 on 6379). Integration tests require the database; auth-session integration tests also require Redis. Docker must be running for these services and Alembic commands.
- No lint, formatter, or typecheck config/tooling exists; don't invent commands.

## Tests

- Run from the repo root: `.venv/bin/python -m pytest`; run the database smoke test with `.venv/bin/python -m pytest tests/integration/test_database.py -q`.
- Bare `pytest` fails with `ModuleNotFoundError: No module named 'app'` (no packaging or conftest path setup) — always use `python -m pytest`.
- Mark new async tests with `@pytest.mark.asyncio`; there is no pytest config changing pytest-asyncio's default strict mode.

## Database and migrations

- `app/models/user.py` defines `User` (`__tablename__ = "users"`) using SQLAlchemy 2.x `Mapped[...]`/`mapped_column(...)`; `app/models/__init__.py` imports it so `Base.metadata` sees the table. Import every new model there or Alembic autogenerate will miss it.
- `alembic/env.py` uses `async_engine_from_config` + `connection.run_sync` because `DATABASE_URL` is asyncpg; a synchronous `engine_from_config` fails with `MissingGreenlet`. Keep model imports in `env.py` as well.
- Migrations in `alembic/versions/`: `044a1e648a26` creates users; `bd78ef120a9c` adds device sessions and refresh tokens. Check the configured database with Alembic before assuming which revision is applied.
- `alembic.ini` sets `script_location = %(here)s/alembic` and `prepend_sys_path = .`; its placeholder `sqlalchemy.url` is overwritten at runtime by `env.py`.

## Layout and conventions

- `app/main.py` creates the FastAPI app and mounts the v1 router from `app/api/v1/__init__.py`.
- Keep the file `app/models/user.py` and the class name **`User`** (singular, as committed); do not rename to `Customer` or `Users`. The Pydantic schemas currently keep plural names (`UsersCreate`, `UsersRead`) in `app/schemas/user.py`, exported via `app/schemas/__init__.py`.
- `EmailStr` requires `email-validator` (pinned). `UsersCreate` lowercases email because the DB unique index is case-sensitive; `UsersRead` omits `password_hash` deliberately.
- Import the settings singleton as `from app.core.config import setting` and the URL as `Database_url` (unusual lowercase name); both are used that way in `app/db/session.py` and `alembic/env.py`.
- `SessionDep = Annotated[AsyncSession, Depends(get_session)]` lives in `app/api/deps.py`; use it in router endpoints; repositories still receive a plain `session: AsyncSession` argument.

## Architecture boundaries

- API routers own HTTP concerns only: route declarations, request/response schemas, status codes, cookies, and translating service/domain exceptions into HTTP responses.
- Keep business rules and orchestration in `app/services/`. Routers must not directly access repositories, models, SQLAlchemy operations, or database transaction methods.
- Keep persistence queries and writes in `app/repositories/`. Repositories receive an `AsyncSession`; services coordinate operations and transactions.
- Keep infrastructure integrations and their policies out of routers. For example, auth routes must not import or call Redis, SMTP/mail, password hashing/verification, token creation, or rate-limiting logic; delegate those operations to services.
- Auth routes should call auth/session services for registration, verification, login, refresh, logout, and session management. The router may set or clear the refresh-token cookie using service-returned credentials.
- Map explicit domain/service exceptions at the API boundary. Do not silently swallow infrastructure or persistence errors.
- Current known debt: `app/api/v1/auth.py` owns Redis verification/rate limits, mail sending, password verification, repository access, and verification database mutation. `app/services/session_service.py` also contains SQLAlchemy queries and transaction handling. Keep these as refactoring work; do not treat them as the desired pattern.

## Current implementation status

| # | Done? | What |
|---|---|---|
| 1–5 | ✅ | User model, Alembic metadata, user migration, and registration/read schemas exist. Two migration files exist; database application state is environment-dependent. |
| 6 | ✅ | Argon2 password hash/verify helpers exist in `app/core/security.py`. |
| 6.5 | 🟡 | Registration endpoint and service/repository exist. Registration flow is implemented, but auth router/service/repository responsibilities need refactoring (see known debt above). |
| 7 | 🟡 | Email verification and resend endpoints exist, using expiring hashed codes in Redis and mail delivery. Review flow boundaries and persistence against the V1 requirements. |
| 8 | 🟡 | Login, short-lived JWT access tokens, rotating opaque refresh tokens, and device-session endpoints exist. `UserSession`/`RefreshToken` models and a migration exist; review architecture and test coverage. |
| 9–12 | ⏳ | Account/wallet creation, deposits, internal transfers, double-entry ledger, idempotency, and reversals are not implemented yet. |
| 13 | 🟡 | Tests cover database connectivity, mail, verification, and auth sessions; financial workflows and broader end-to-end/concurrency scenarios remain. |
| 14 | ⏳ | V1 delivery polish remains. |

The current auth implementation uses short-lived JWT access tokens and rotating opaque refresh tokens. Check the existing models, migrations, services, and tests before changing this design.

▣  Build · Nemotron 3.5 Lightning Free · 2m 42s
hm let me take my time to decide 
+ Thought: 1.7s
No rush at all — your project, your pace. 
Where you are right now (as of today):
- ✅ Steps 1–5 done (model, migration, schemas, basic plumbing).  
- ⏳ Steps 6–14 pending; you can tackle them whenever you’re ready.  
- Docker daemon is stopped — start it with docker compose up -d db whenever you restart work.  
- app/api/deps.py (SessionDep alias) and argon2-cffi are installed; the rest of the service/repository/endpoint is yours to implement whenever you say.

Whenever you’re ready, the roadmap, the “write by hand / delegate” checklist, and the interview‑question bank are all still here. Just message me or run .venv/bin/python -m pytest whenever you want to continue.

Good luck, and feel free to ping me whenever you’re ready to move forward.