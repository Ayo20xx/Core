# CORE Architecture Trade-offs

## Purpose and status

This document records selected architecture decisions, alternatives, costs, and
deliberately deferred work for CORE. It is the tracked implementation reference
for this architecture. It describes intended future behavior; it does not claim
that these features have been implemented.

The current requirements are in [`docs/requirements.md`](docs/requirements.md).
Where the requirements do not specify a detail, this document identifies it as
an architecture decision or an open policy question rather than silently
rewriting the requirements.

## A. User–Account–Wallet relationships

### Engineering problem

CORE needs to distinguish customer identity from financial relationships and
currency balances while meeting V1's one-account provisioning scope without
blocking future personal and business accounts.

### Alternatives considered

1. Make each User itself the financial account and attach balances directly to
   it.
2. Give each User exactly one Account permanently, with a unique database
   constraint on `Account.user_id`.
3. Give each User one Account during V1 registration, while the data model
   permits multiple Accounts per User.
4. Put all currency balances into one Wallet record with one column per
   currency.
5. Give each Account one Wallet per currency.

### Selected approach

- `User` represents customer identity and authentication.
- `Account` represents a financial relationship and belongs to exactly one
  User.
- The database architecture supports a User owning multiple Accounts.
- V1 registration creates exactly one Account per User. Additional personal
  or business Accounts are outside this phase.
- Each Account belongs to exactly one User.
- Each Wallet belongs to exactly one Account.
- Each Account may have multiple currency-specific Wallets, with at most one
  Wallet for each currency.
- The database must not permanently constrain `Account.user_id` to be unique
  if that would prevent the agreed future multiple-account architecture.

### Rationale

Identity and financial-account lifecycles are different concerns. The
one-to-many User–Account relationship accommodates future account products
without changing the core relationship shape. Separate currency Wallets avoid
mixing different denominations and currency-specific precision in a single
balance. A unique `(account_id, currency_code)` constraint makes the intended
currency-specific wallet identity explicit.

### Disadvantages and limitations

- V1's “exactly one Account” behavior is enforced by registration/business
  logic rather than a permanent database uniqueness constraint. Future
  account-creation paths must not accidentally violate the V1 behavior before
  that functionality is approved.
- Applications performing multi-currency operations must explicitly check
  currency compatibility; separate wallets do not define exchange or
  conversion semantics.
- Business account ownership, membership, and authorization rules are not
  defined.

### Deliberately postponed

- Business-account functionality and additional-account flows.
- Account ownership or membership by multiple Users.
- Cross-currency transfers, conversion, and exchange rates.
- Account product-specific rules.

## B. Account lifecycle

### Engineering problem

CORE needs its own auditable financial-account lifecycle without confusing
authentication, KYC verification, or fraud risk with the Account's status.

### Alternatives considered

1. Use only `User.is_active` or email verification to gate financial access.
2. Let KYC or Fraud Detection directly change CORE Account records.
3. Let CORE own Account lifecycle and consume external verification/risk facts.

### Selected approach

- Account statuses are `PENDING`, `ACTIVE`, `SUSPENDED`, and `CLOSED`.
- A newly created Account starts as `PENDING`.
- CORE owns Account lifecycle decisions and authorization of its own financial
  operations.
- Every Account status change is auditable.
- KYC verification and fraud restrictions are independent concerns. Successful
  KYC verification alone must not automatically override an active fraud
  restriction or force Account activation.
- Until the KYC service exists, development/testing activation must use a
  development-only mechanism. Do not expose unrestricted production
  activation functionality.

### Rationale

User authentication status answers whether the customer can authenticate;
KYC status answers a verification question; fraud restrictions represent risk
controls; Account status represents CORE's financial lifecycle decision.
Keeping these distinct prevents a signal from one domain from silently
granting financial capability. CORE can consider both KYC and fraud facts and
make its own audited lifecycle decision.

### Disadvantages and limitations

- CORE must define permitted status transitions and which statuses permit each
  financial operation before such operations ship.
- Until a production activation policy exists, newly registered Accounts
  remain `PENDING`.
- Development-only activation needs reliable environment gating and must not
  be reachable in production.

### Deliberately postponed

- Production activation workflow and status-transition policy.
- Administrative activation API.
- KYC- or fraud-driven activation/restriction automation.
- Transition matrix and operation-by-operation status permissions.

## C. Service boundaries

### Engineering problem

Identity, financial accounts, verification, fraud risk, and external banking
integrations have different ownership and availability needs. Their records
must have clear authoritative owners.

### Alternatives considered

1. Put KYC and fraud tables in CORE and use cross-domain joins.
2. Make KYC or Fraud Detection own or directly mutate CORE Accounts.
3. Separate services and databases, with CORE making its own account and
   authorization decisions.

### Selected approach

- **CORE** owns Users, Accounts, Wallets, Account lifecycle, and relevant local
  audit records.
- **KYC service** is independently deployable, owns its database, KYC
  verification records, and verification lifecycle. Initially it maintains one
  current verification record per customer; attempt/history records may be
  added later.
- **Fraud Detection service** is independently deployable, owns its database,
  risk assessments, and fraud restrictions.
- **FORGE** owns external banking provider integrations and synchronization.
  It is separate from CORE, KYC, and Fraud Detection.
- Do not create a KYC table or authoritative `kyc_status` field in CORE's
  `User` table.
- CORE may later maintain a limited local projection of external-service state
  for authorization performance. Such a projection is not authoritative and
  must not become the source of truth.

### Rationale

Independent ownership avoids schema and deployment coupling, prevents
duplicated authoritative data, and allows each service to evolve separately.
CORE remains accountable for CORE Account status and financial-operation
authorization. FORGE stays focused on external banking integrations rather
than becoming a general-purpose domain coordinator.

### Disadvantages and limitations

- Independent databases prevent ordinary cross-service transactions and joins.
- Local projections can be stale and require explicit freshness and outage
  policies.
- Event delivery and consumers introduce eventual consistency, replay, and
  duplicate-message concerns.

### Deliberately postponed

- Implementing the KYC or Fraud Detection services.
- KYC attempt/history records.
- Local projections in CORE.
- Detailed data contracts and availability/freshness policies.

## D. Future inter-service communication

### Engineering problem

Independently deployable services need to share relevant facts without taking
ownership of another service's database or creating synchronous availability
dependencies.

### Alternatives considered

1. Direct synchronous service-to-service calls.
2. Shared database or shared authoritative tables.
3. Event-driven communication, with each service retaining ownership of its
   own records.
4. Use FORGE as a central event broker.

### Selected approach

The intended direction is event-driven communication:

- KYC may publish a fact such as a verification-completed event.
- CORE consumes that fact and decides whether its Account should transition
  from `PENDING` to `ACTIVE`.
- Fraud Detection may publish risk decisions or restriction events.
- CORE consumes relevant facts and makes its own Account lifecycle and
  financial-operation authorization decisions.
- Events represent facts that occurred; they are not commands authorizing an
  external service to mutate CORE's database.
- FORGE is not the central event broker.
- The message broker is undecided.

### Rationale

Events reduce runtime availability coupling and preserve service ownership.
Treating an event as a fact allows CORE to apply its own policy, combine KYC
and fraud information, and record its own lifecycle decision.

### Disadvantages and limitations

- Consumers may receive duplicate or out-of-order events.
- Delivery is eventually consistent; Account decisions may lag external facts.
- Reliable publication and consumption need operational infrastructure and
  clearly versioned contracts.

### Deliberately postponed

- RabbitMQ, Kafka, or any other broker selection or deployment.
- Transactional outbox.
- Retry and dead-letter infrastructure.
- Idempotent event consumers.
- Event schemas, compatibility, and versioning implementation.
- Any event infrastructure in CORE, KYC, Fraud Detection, or FORGE.

## E. Wallet and currency representation

### Engineering problem

Balances must be exact, currency-scoped, protected against negative values,
and extensible beyond EUR without assuming all currencies use the same minor
unit precision.

### Alternatives considered

1. Store balances as `FLOAT`/`DOUBLE`.
2. Store formatted decimal values or use decimal values through floating-point
   paths.
3. Store integer minor units and an explicit currency code.
4. Use a separate balance column per currency.

### Selected approach

- `currency_code` is `String(3)`, following ISO 4217 currency-code conventions.
- EUR is the only supported currency in V1.
- Application-level validation rejects currencies not supported by this
  deployment.
- A V1 database constraint also restricts stored currency to EUR.
- Monetary balance field: `balance_minor_units`, stored as PostgreSQL `BIGINT`
  and represented as a Python `int`.
- Initial balance is zero.
- A database check constraint prevents negative balances.
- A unique `(account_id, currency_code)` constraint permits at most one wallet
  for each currency per Account.
- Future currencies are enabled deliberately through application changes and
  database migrations.
- The ledger is the financial source of truth. Wallet balances are controlled
  projections of ledger activity, not an independent replacement for the
  ledger.

### Rationale

Binary floating-point cannot exactly represent many decimal fractions, so
repeated financial arithmetic can accumulate rounding error. Integer minor
units make the stored amount exact and straightforward to constrain. Separate
currency codes prevent values in different denominations from being silently
combined.

Different currencies do not all use two minor-unit digits: some use zero and
some use three or other conventions. When multi-currency support expands, the
system must use currency-specific precision/formatting rules rather than
assuming every integer amount is divided by 100. This does not change the
stored integer representation.

### Disadvantages and limitations

- Application code must know which currency codes are supported and their
  precision.
- Currency enablement requires a deliberate migration to widen the V1 EUR-only
  database constraint.
- Integer values need currency context to be interpreted or displayed.
- A balance projection must be reconciled with ledger activity.

### Deliberately postponed

- Supporting currencies other than EUR.
- Currency conversion, rates, rounding policy, and cross-currency operations.
- Currency-specific precision registry implementation.
- Balance projection/reconciliation workflows beyond the future ledger
  architecture.

## F. Account status audit

### Engineering problem

CORE needs a durable history of lifecycle decisions, including who or what
caused a change, without overwriting prior evidence or coupling all actor types
to one actor table.

### Alternatives considered

1. Keep only the current status on Account.
2. Put audit fields directly on Account and overwrite them at every change.
3. Store append-only events in a separate `AccountStatusAudit` table.

### Selected approach

Use a separate `AccountStatusAudit` table with:

- UUID primary key.
- Account foreign key.
- Nullable previous status.
- New status.
- Actor type.
- Nullable actor ID.
- Optional reason.
- Timezone-aware `changed_at`.

The initial creation event is:

| Field | Value |
|---|---|
| Previous status | `NULL` |
| New status | `PENDING` |
| Actor type | `SYSTEM` |
| Actor ID | `NULL` |
| Reason | `ACCOUNT_CREATED` |

Account status updates and their audit records are persisted in the same
transaction. Audit records are append-only at the application level; do not
introduce update/delete operations for them.

### Rationale

A separate record preserves prior decisions and supports operational review.
Actor ID is nullable because system-created events have no human actor, and
future actor types may belong to separate services or identity domains. A
conventional foreign key from one `actor_id` column cannot reference multiple
unrelated actor tables based on `actor_type`; polymorphic IDs therefore require
application-level interpretation or a future shared actor registry, not a
misleading ordinary FK.

### Disadvantages and limitations

- Application-level append-only rules do not by themselves prevent direct SQL
  modification by privileged database users.
- Polymorphic actor IDs cannot be protected by one ordinary FK.
- Audit retention, archival, and access policy need a later privacy/compliance
  decision.

### Deliberately postponed

- Database permission/trigger enforcement of audit immutability.
- A shared actor registry or service-specific actor resolution.
- Audit archival and retention schedule.

## G. Financial record retention and deletion

### Engineering problem

Account closure and customer deletion must not erase audit or financial
history, while legal privacy and retention obligations may impose further
requirements.

### Alternatives considered

1. Cascade-delete Account, Wallet, and audit records when a User is deleted.
2. Physically delete an Account when it is closed.
3. Restrict deletion of Users/Accounts referenced by financial or audit
   records; represent closure as a lifecycle transition.

### Selected approach

- Financial records must not be silently cascade-deleted.
- User deletion is rejected when financial records exist.
- Account closure is a lifecycle transition, not physical deletion.
- Use restrictive foreign-key behavior for relevant financial and audit
  relationships.
- Retention and privacy obligations may require additional policies later.

### Rationale

Deletion would destroy information needed to explain balances, audit
decisions, and reconcile future ledger entries. Restrictive relationships make
the retention boundary explicit instead of relying on service callers to
remember a cascade policy.

### Disadvantages and limitations

- Deletion and privacy requests require a deliberate policy; retaining records
  does not itself settle lawful retention periods or personal-data handling.
- Closed records require lifecycle-aware queries and authorization.

### Deliberately postponed

- Retention duration, archival, anonymization, and privacy-request procedures.
- Physical deletion exceptions and their approval process.

## H. Registration transaction ownership

### Engineering problem

User registration must not leave a User without its required initial Account,
EUR Wallet, and status audit if any provisioning step fails.

### Alternatives considered

1. Commit User first, then provision Account and Wallet in later transactions.
2. Put provisioning and commit decisions in the HTTP route.
3. Let `AuthService.register()` coordinate all database writes with one shared
   session and one transaction.
4. Introduce a new Unit of Work abstraction.

### Selected approach

- `AuthService.register()` coordinates customer registration.
- It creates the User and coordinates Account provisioning.
- One shared `AsyncSession` persists the User, Account, EUR Wallet, and initial
  `AccountStatusAudit` in one transaction.
- Use `flush()` where necessary to obtain generated IDs or surface constraints,
  without committing.
- A single successful commit occurs at the end.
- Any failure rolls back the complete registration transaction.
- Verification email is sent only after successful commit.
- `AccountService` owns Account provisioning business logic.
- Repositories handle persistence only and do not independently commit.
- Follow existing transaction conventions; do not introduce a new Unit of Work
  abstraction.

### Rationale

One database transaction prevents partially provisioned registrations.
Keeping the registration service as transaction coordinator follows the
existing service convention and avoids introducing a new abstraction before
there is a demonstrated need. Sending email after commit avoids sending a
verification message for a registration that did not persist.

### Disadvantages and limitations

- Any provisioning failure prevents User registration too.
- Email is an external side effect and is not atomic with the database; a
  committed registration may still require verification-email resend.
- Service and repository methods must make transaction ownership explicit.

### Deliberately postponed

- Unit of Work abstraction.
- Transactional email/outbox delivery.
- Account creation outside registration.
- Distributed transaction across CORE and another service.

## I. Error handling

### Engineering problem

Duplicate-email feedback should be useful without misclassifying unrelated
constraint violations or relying on a race-prone pre-check.

### Alternatives considered

1. Map every `IntegrityError` to `EmailAlreadyRegistered`.
2. Pre-check email and assume the result is authoritative.
3. Pre-check for friendly feedback, retain the database unique constraint, and
   map only the known users-email uniqueness violation.

### Selected approach

- Pre-check email availability for a friendly early response.
- The database unique constraint remains the final authority because concurrent
  requests may race.
- Only the known users-email uniqueness violation maps to
  `EmailAlreadyRegistered`.
- Do not convert every `IntegrityError` into a duplicate-email error.
- Unrelated integrity failures must not be misclassified.
- Registration rolls back fully on failure.
- Do not expose raw database errors to API clients.
- Precise database error mapping alone is not claimed to prevent email
  enumeration; that is a separate security consideration.

### Rationale

A pre-check improves the ordinary user experience, but cannot provide
concurrency safety. Constraint-specific mapping gives clients the correct
duplicate response without hiding defects in Account, Wallet, or audit
provisioning. Error mapping and account-enumeration policy address different
threats and must not be conflated.

### Disadvantages and limitations

- Constraint-specific database diagnostics may depend on PostgreSQL driver
  metadata and stable constraint names.
- A pre-check can reveal whether an email is registered unless response policy
  deliberately prevents that disclosure.
- Unexpected persistence failures still require safe generic API responses
  and server-side logging.

### Deliberately postponed

- A broader registration account-enumeration policy.
- Retry policy for transient persistence failures.
- Mapping each future domain constraint to a public response.

## J. Testing strategy

### Engineering problem

Business rules, database constraints, rollback guarantees, migrations, and
external side-effect ordering need different test levels.

### Alternatives considered

1. Unit tests only.
2. PostgreSQL integration tests only.
3. Layered unit, integration, and migration testing with focused end-to-end
   coverage.

### Selected approach

Use unit tests for business/service behavior and PostgreSQL-backed integration
tests for constraints, transaction boundaries, and migration behavior. Cover
positive and negative cases, including:

- Account creation success and failure.
- Permitted and forbidden lifecycle transitions.
- Wallet creation and initial zero balance.
- Duplicate currency-wallet rejection.
- Unsupported currency rejection.
- Negative-balance rejection.
- Initial and subsequent audit records.
- Financial-record deletion restrictions.
- Registration transaction success.
- Rollback when any provisioning stage fails.
- Duplicate email handling.
- Unrelated integrity errors.
- Verification-email behavior after commit.
- Migration upgrade and downgrade.
- PostgreSQL constraints.
- Relevant concurrency scenarios, including duplicate registration races.
- Idempotency behavior when financial operations are implemented.

### Rationale

Unit tests make policy decisions fast to exercise. Real PostgreSQL tests verify
database constraints and rollback behavior that mocks cannot establish.
Migration tests ensure the deployed schema can be upgraded and downgraded.

### Disadvantages and limitations

- PostgreSQL tests need the configured database service and migration state.
- Failure injection can be more complex than happy-path tests.
- Concurrency tests can be timing-sensitive and must assert durable outcomes,
  not scheduler order.

### Deliberately postponed

- Writing or modifying tests in this documentation batch.
- Full financial-workflow tests before deposits/transfers exist.
- Idempotency and ledger concurrency tests until those operations are
  implemented.

## Requirements reconciliation

The architecture is intended to preserve, not silently rewrite,
[`docs/requirements.md`](docs/requirements.md).

### Aligned

- One Account per customer in V1 and future multiple-account architecture are
  both present in §3.2. The selected model supports multiple Accounts while V1
  registration creates exactly one.
- §3.2 lists `PENDING`, `ACTIVE`, `SUSPENDED`, and `CLOSED`, and requires
  auditable status changes. The selected initial state is `PENDING`, with a
  separate status audit.
- §3.3 requires each Account to receive an EUR Wallet, one wallet per
  account/currency, integer minor-unit balances, non-negative balances, and
  future currency extensibility.
- §4 requires PostgreSQL constraints, transactions, migrations, and financial
  atomicity. The selected design uses these practices for registration
  provisioning.
- §6 identifies CORE and FORGE as separate ownership areas. The selected KYC
  and Fraud Detection boundaries add detail without assigning either service
  ownership of CORE accounts.

### Ambiguous or not specified

- **PENDING initial status:** requirements list PENDING as supported but do not
  explicitly say it is the creation status. The architecture selects it.
- **Creation timing/atomicity:** automatic Account/Wallet creation is aligned
  with §2 and §7, but the requirements do not explicitly say all four records
  must be created during the registration transaction. The architecture selects
  that behavior.
- **Initial balance:** requirements require integer cents and non-negative
  balances, but do not state the initial amount. The architecture selects zero.
- **Initial audit event:** requirements require status changes to be auditable
  but do not prescribe a creation event or its actor/reason metadata. The
  architecture selects `NULL -> PENDING`, actor `SYSTEM`, no actor ID, and
  reason `ACCOUNT_CREATED`.
- **Currency restriction enforcement:** EUR-only V1 and future currencies are
  aligned, but the requirements do not say whether EUR-only should be enforced
  in the database, application, or both. The architecture selects both.
- **KYC/Fraud Detection:** the requirements discuss security and identify FORGE
  as future scope, but do not define KYC/Fraud Detection service ownership,
  databases, or event interaction. These are additional architecture
  decisions.
- **Retention/privacy:** the requirements prohibit deleting posted ledger
  entries and require auditability, but do not define customer deletion,
  privacy requests, anonymization, or retention periods.
- **Business accounts:** future multiple Accounts are mentioned, but business
  account types and ownership models are not defined.

### Potential requirement clarification

No requirements change is made in this batch. For a future approved revision,
consider adding exact clauses that:

1. An Account and its EUR Wallet are provisioned with the User during
   registration and all are committed atomically.
2. Newly created Accounts have `PENDING` status and receive an initial audit
   record with `NULL -> PENDING`.
3. New EUR Wallets start at zero integer minor units.
4. The database currency constraint permits EUR only in V1.
5. The database relationship supports multiple Accounts per User, while V1
   registration creates exactly one.
6. KYC and Fraud Detection are independent authorities for their respective
   records; CORE consumes their facts but owns CORE Account lifecycle decisions.

These are proposed clarifications, not current requirements.
