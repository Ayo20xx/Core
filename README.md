# Core

[![CI](https://github.com/Ayo20xx/Core/actions/workflows/ci.yml/badge.svg)](https://github.com/Ayo20xx/Core/actions/workflows/ci.yml)

Core is a banking backend built with FastAPI and PostgreSQL. It is designed to be the source of truth for customers, accounts, wallets and, eventually, money movement between them.

**Status: in active development.** Authentication and sessions work end to end. The account and wallet layer is built and tested, but not yet connected to registration. Transfers and the ledger are next. This is a learning project, so don't use it with real money or real customer data.

| Area | State |
|---|---|
| Registration and email verification | Done |
| Login, refresh tokens and device sessions | Done |
| Accounts, EUR wallets and status audits | Built and tested, not yet called by the API |
| Deposits, transfers, ledger, idempotency and reversals | Planned |

The full V1 scope is in [docs/requirements.md](docs/requirements.md).

## How it works

```mermaid
flowchart LR
    Client -->|HTTP| Routes[API routes]
    Routes --> Services
    Services --> Repositories
    Repositories --> PG[(PostgreSQL)]
    Services -->|codes and login limits| Redis[(Redis)]
    Services -->|verification codes| SMTP[Mail server]
```

Routes handle HTTP, services hold the business rules and decide when to commit, and repositories only read and write data.

### Data model

```mermaid
erDiagram
    USERS ||--o| ACCOUNTS : owns
    ACCOUNTS ||--o{ WALLETS : holds
    ACCOUNTS ||--o{ ACCOUNT_STATUS_AUDITS : records
    USERS ||--o{ USER_SESSIONS : "signs in with"
    USER_SESSIONS ||--o{ REFRESH_TOKENS : rotates
```

## Design decisions

**Money is stored as whole cents.** Wallet balances are integers, never floats. PostgreSQL itself rejects a negative balance, a currency other than EUR, or a second wallet in the same currency.

**Financial records can't be deleted by accident.** Foreign keys use `RESTRICT`, so deleting a user who has an account fails instead of removing the history.

**An account is created all at once.** The account, its EUR wallet and its first audit record are written together. If any part fails, none of it is saved. A database constraint means two simultaneous attempts still create only one account.

**Refresh tokens work once.** Each refresh replaces the token, and only a SHA-256 hash is stored. If a used token appears again, Core treats it as stolen and revokes that device's session. The cost is that a client sending the same token twice by mistake is also signed out.

**Sessions can be revoked immediately.** Access tokens are JWTs, but every authenticated request also checks the session in PostgreSQL. That costs extra database reads, and means signing out a device takes effect straight away.

**Login gives little away.** Passwords are hashed with Argon2. An unknown email still goes through a password check, so response time doesn't reveal which emails exist.

More alternatives and their costs are in [TRADEOFFS.md](TRADEOFFS.md). It describes the intended design, parts of which aren't built yet.

## Run it locally

You need Python 3.12 and Docker.

```bash
git clone https://github.com/Ayo20xx/Core.git
cd Core
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Generate a signing key:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

In `.env`, set `JWT_SECRET_KEY` to that value, and fill in `SMTP_USER` and `SMTP_PASSWORD`. If you don't have a mail account to use, put any placeholder in both and follow the [no-email step](#without-a-mail-account) below.

Start PostgreSQL and Redis, apply the migrations, and run the API:

```bash
docker compose up -d
python -m alembic upgrade head
uvicorn app.main:app --reload
```

Interactive documentation is at <http://localhost:8000/docs>.

### Configuration

| Variable | Required | Default |
|---|---|---|
| `APP_NAME` | Yes | |
| `ENVIRONMENT` | Yes | `production` or `prod` makes the refresh cookie HTTPS-only |
| `DATABASE_URL` | Yes | |
| `JWT_SECRET_KEY` | Yes | At least 32 characters |
| `SMTP_USER`, `SMTP_PASSWORD` | Yes | |
| `SMTP_HOST`, `SMTP_PORT` | No | `smtp.fastmail.com`, `587` |
| `REDIS_URL` | No | `redis://localhost:6379/0` |
| `ACCESS_TOKEN_TTL_MINUTES` | No | `15` |
| `REFRESH_TOKEN_TTL_DAYS` | No | `30` |

## Try it

Register:

```bash
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"ada@example.com","first_name":"Ada","last_name":"Obi","password":"a-long-test-password"}'
```

Verify the email with the six-digit code you receive:

```bash
curl -X POST http://localhost:8000/api/v1/auth/verify \
  -H 'Content-Type: application/json' \
  -d '{"email":"ada@example.com","code":"123456"}'
```

Log in. The access token is in the response, and the refresh token is set as an HTTP-only cookie, saved here in `cookies.txt`:

```bash
curl -X POST http://localhost:8000/api/v1/auth/login \
  -c cookies.txt \
  -H 'Content-Type: application/json' \
  -d '{"email":"ada@example.com","password":"a-long-test-password","device_name":"Laptop"}'
```

```json
{
  "access_token": "eyJhbGciOi...",
  "token_type": "bearer",
  "expires_in": 900
}
```

List your signed-in devices:

```bash
curl http://localhost:8000/api/v1/auth/sessions \
  -H 'Authorization: Bearer YOUR_ACCESS_TOKEN'
```

Get a new access token:

```bash
curl -X POST http://localhost:8000/api/v1/auth/refresh -b cookies.txt -c cookies.txt
```

### Without a mail account

Registration still succeeds if the email can't be sent. For local testing, mark the address as verified in the database instead:

```bash
docker compose exec db psql -U core_user -d core_db \
  -c "UPDATE users SET email_verified_at = now() WHERE email = 'ada@example.com';"
```

## API

All paths start with `/api/v1/auth`.

| Method | Path | Purpose | Needs |
|---|---|---|---|
| `POST` | `/register` | Create a customer and send a code | |
| `POST` | `/verify` | Confirm the email address | |
| `POST` | `/verify/resend` | Send a new code | |
| `POST` | `/login` | Start a session on a device | |
| `POST` | `/refresh` | Replace the refresh token | Refresh cookie |
| `POST` | `/logout` | End the current session | Access token |
| `GET` | `/sessions` | List sessions, including ended ones | Access token |
| `DELETE` | `/sessions/{session_id}` | Sign out one device | Access token |

Limits that apply:

- **Login:** blocked after 5 failures for an email or 30 for an IP address, in a 15-minute window.
- **Verification codes:** last 15 minutes and allow 5 attempts. A new one can be requested every 60 seconds.

## Tests

With PostgreSQL and Redis running and migrations applied:

```bash
python -m pytest -q
```

The suite has unit tests for the business rules and integration tests that run against real PostgreSQL. They cover constraint violations, rollback when account creation fails, simultaneous account creation, and refresh token reuse.

The migration test resets its database, so it is skipped unless you give it a separate one:

```bash
docker compose exec db createdb -U core_user core_migration_test
```

```bash
MIGRATION_TEST_DATABASE_URL=postgresql+asyncpg://core_user:core_dev_password@localhost:5442/core_migration_test \
  python -m pytest -q
```

CI runs the whole suite, including the migration test, for pull requests and pushes to `main`.

## Known limitations

- Registration creates a user, but not yet an account or wallet.
- A successful login also clears the failure count for its IP address, which weakens the per-IP limit.
- Registering an email that is already in use says so, which reveals that the account exists.
- The client IP comes from the direct connection. Behind a proxy, all users would share one limit unless the server is set up to trust forwarded addresses.
- The database allows one account per user. `TRADEOFFS.md` plans for several, so the constraint will need to change.

## Roadmap

1. Create the account and wallet during registration
2. Admin deposits recorded as balanced ledger entries
3. Transfers between customers, safe under simultaneous requests
4. Idempotency keys, so a repeated request can't pay twice
5. Transaction history and reversals
6. Deposits from [Forge](https://github.com/Ayo20xx/Forge), a separate service that collects bank transactions
