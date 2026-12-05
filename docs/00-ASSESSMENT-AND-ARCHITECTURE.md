# Multi-Tenant Hospitality SaaS — Assessment, Architecture & Roadmap

## 1. Project assessment
- Directory was **empty** (no frontend, backend, config, docs). Greenfield build.
- Toolchain: Python 3.13, Node 26, npm 11. **No local PostgreSQL / Redis installed.** No Docker (by requirement).
- Consequence: local dev uses `DATABASE_URL` (Neon in practice). If unset, settings fall back to SQLite so unit tests run anywhere; Postgres-only guarantees (exclusion constraints, `select_for_update`) are validated against Neon/Postgres in CI/staging. Redis is optional locally (falls back to LocMem cache + eager Celery) and required in production.

## 2. System architecture
```
 Browser (React+TS+Tailwind, Vite SPA; SSR/prerender for public pages in later phase)
    │  HTTPS (via load balancer / Cloudflare)
 Django 5 + DRF (ASGI, Daphne/Uvicorn)  ── Channels (WebSockets) ── Redis
    │            │
    │            └── Celery workers/beat ── Redis broker ── Brevo, Monime, R2
 PostgreSQL (Neon, pooled endpoint)        Cloudflare R2 (media + encrypted backups)
```
- **Modular monolith** (apps under `backend/apps/`), service-layer business logic, thin views.
- **Tenancy model:** shared schema, row-level tenancy. Every tenant-owned row has `tenant` FK (+ `branch` FK where branch-owned). Chosen over schema-per-tenant for Neon compatibility, simple migrations, and horizontal scale.
- **Tenant resolution (server-side, never trusted from client):**
  1. Authenticated staff/customer: tenant comes from the user's record (`user.tenant`), not the request.
  2. Public endpoints: tenant from URL slug (`/api/v1/public/hotels/<slug>/…`) or, later, `Host` header → `TenantDomain`.
  3. Platform admin: `tenant is NULL`, `is_platform_admin`; may target a tenant explicitly through audited admin endpoints.
- **Isolation enforcement layers:** `TenantScopedManager`/queryset (`.for_request()`), `TenantScopedViewSet` mixin that forces `tenant`/`branch` filtering and injects them on create (clients can't set them), permission classes, DB FKs + composite unique constraints including `tenant_id`, and cross-tenant tests.
- **Branch isolation:** `BranchScopedMixin` — users with `branch` set see only that branch; users with `branch=NULL` and a tenant-wide role see all branches.
- **Concurrency:** Postgres `ExclusionConstraint` (btree_gist) on `(room, daterange)` for active reservations + `transaction.atomic` + `select_for_update`; same for beds; idempotency keys (unique) on payments; webhook event-id uniqueness for replay protection; `F()` expressions + row locks for stock.
- **Money:** `Decimal` only, immutable ledger (append-only; corrections via reversal entries), server-side pricing engine.

## 3. Multi-tenant database design (core entities)
| Domain | Tables (all carry `tenant_id`; ★ also `branch_id`) |
|---|---|
| Platform | Tenant, TenantDomain, SubscriptionPlan, TenantSubscription, AuditLog, BackupRecord, RestoreRecord |
| Identity | User (UUID, email unique per scope), Role, Permission(codename), RolePermission, UserRole, InvitationToken, EmailVerificationCode, LoginAttempt, TermsAcceptance |
| Org | Branch, Department, Employee ★, SalaryStructure, SalaryComponent, PayrollPeriod, Payslip |
| Inventory | RoomCategory, Room ★, Bed ★, RoomImage, Amenity, RoomBlock (maintenance/OOS) |
| Booking | Guest, Reservation ★ (+ExclusionConstraint), ReservationRoom, ReservationGuest, BookingActivity (immutable), GroupBooking, CancellationPolicy |
| Pricing | RatePlan, SeasonalRate, TaxRule, Promotion, PromoCode |
| Money | Folio ★, FolioLine, Payment ★, PaymentAttempt, WebhookEvent, Refund, LedgerEntry (immutable), Invoice, Receipt, CashierShift ★ |
| Ops | HousekeepingTask ★, MaintenanceTicket ★, Service, ServiceRequest ★, MenuItem, Order ★, Venue, EventInquiry, EventBooking, LostItem, Complaint, QRCode |
| Procurement | Supplier, InventoryItem ★, StockMovement ★, PurchaseOrder ★, Expense ★ |
| Engagement | Review, Notification, NotificationPreference, WebsiteSettings, Page/FAQ/Testimonial |

Conventions: UUID public ids, `created_at/updated_at`, soft-deactivate (`is_active`) instead of delete for operational data, `PROTECT` on financial FKs, indexes on `(tenant, …)` access paths, CHECK constraints (`check_out > check_in`, non-negative amounts).

## 4. Role & permission matrix (backend-enforced via permission codenames)
Legend: ● full · ◐ own/limited · ○ none. Columns: Plat=Platform Admin, Own=Tenant Owner, GM, BM=Branch Mgr, Rec=Receptionist, Cash=Cashier, Acct=Accountant, HR, HKM/HKS=Housekeeping Mgr/Staff, MM/MS=Maintenance, Rest=Restaurant/Kitchen, Store, Sec, Evt, Guest.

| Module | Plat | Own | GM | BM | Rec | Cash | Acct | HR | HKM | HKS | MM | MS | Rest | Store | Evt | Guest |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Tenants/subscriptions | ● | ◐ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Branches | ● | ● | ● | ◐ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Staff/roles | ● | ● | ● | ◐ | ○ | ○ | ○ | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Rooms/rates | ● | ● | ● | ● | ◐ view | ○ | ○ | ○ | ◐ status | ◐ view | ◐ view | ○ | ○ | ○ | ○ | public |
| Reservations | ● | ● | ● | ● | ● | ◐ view | ◐ view | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ◐ own |
| Check-in/out | ● | ● | ● | ● | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Payments/shifts | ● | ● | ● | ● | ◐ | ◐ own | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ◐ own |
| Accounting/reports | ● | ● | ● | ◐ branch | ○ | ○ | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Payroll | ● | ● | ◐ | ○ | ○ | ○ | ◐ | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ (staff: own slip) |
| Housekeeping | ● | ● | ● | ● | ◐ | ○ | ○ | ○ | ● | ◐ assigned | ○ | ○ | ○ | ○ | ○ | ○ |
| Maintenance | ● | ● | ● | ● | ◐ report | ○ | ○ | ○ | ◐ report | ◐ report | ● | ◐ assigned | ○ | ○ | ○ | ○ |
| Restaurant/orders | ● | ● | ● | ● | ◐ | ◐ | ○ | ○ | ○ | ○ | ○ | ○ | ● | ○ | ○ | ◐ own |
| Inventory/procurement | ● | ● | ● | ● | ○ | ○ | ◐ | ○ | ◐ request | ○ | ◐ request | ○ | ◐ request | ● | ○ | ○ |
| Events | ● | ● | ● | ● | ◐ | ○ | ◐ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ● | inquiry |
| Backups/restore | ● | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |
| Audit logs | ● | ◐ tenant | ◐ | ◐ branch | ○ | ○ | ◐ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ | ○ |

Implementation: `Permission` codenames like `rooms.manage`, `payments.record_cash`, `payroll.view_all`; `Role` = named bundle per tenant (system roles seeded per tenant, custom roles allowed); DRF `HasTenantPermission('codename')`; object-level checks for "own".

## 5. Implementation roadmap (status tracked in `docs/STATUS.md`)
Phases 1–12 exactly as specified in the brief. Delivered in vertical slices, each with migrations + tests + docs update before moving on:
1. Assessment/architecture (this doc) ✔
2. Core: settings, env, Celery/Redis/Channels config, tenants, branches, accounts, auth (JWT rotation, lockout, email verify, forced password change), RBAC, audit
3. Platform admin: hotel onboarding service (tenant + admin user + defaults + Brevo email), tenant mgmt APIs
4–10. Domain modules in order: rooms/beds → public site + availability → reservations/front desk → payments/Monime → ops → HR/payroll/inventory → reports/reviews/promos/backups
11. Security/concurrency/perf testing
12. Frontend wiring, docs, cleanup

Frontend (Vite+React+TS+Tailwind, Framer Motion, R3F) starts after the API contract for each phase exists; public pages get prerendering in phase 5.

## 6. External integrations
| Service | Needs | Notes |
|---|---|---|
| Neon Postgres | `DATABASE_URL` (pooled), `sslmode=require` | Backups via `pg_dump` against direct (non-pooled) endpoint; Neon branches/PITR for restore |
| Redis | `REDIS_URL` | cache, Celery broker/result, Channels layer, throttling |
| Brevo | `BREVO_API_KEY`, sender | transactional API (v3 `/smtp/email`), templates rendered server-side |
| Monime | API key, space id, webhook secret | **Must verify against official docs before coding**; I have no verified knowledge of its exact endpoints/signature scheme — payment adapter will sit behind an interface, implemented after reading docs |
| Google OAuth | client id/secret | verify ID token server-side (`google-auth`) |
| Cloudflare R2 | account id, access keys, bucket | S3-compatible (`boto3`/`django-storages`); backups encrypted client-side (AES-GCM/Fernet) before upload |

## 7. Security architecture
- Auth: short-lived JWT access (10 min) + rotating, blacklisted refresh; Argon2 hashing; progressive lockout (Redis counters + DB `LoginAttempt`); `must_change_password` gate enforced by a permission class on all endpoints except change-password/logout.
- Onboarding: temp password pattern from brief is a *weak, predictable credential*. Mitigation: account starts `is_active_invited=False`; user must redeem a **single-use, 48h hashed invitation token** which forces password set; the temp password is only valid after token redemption and expires in 48h, and `must_change_password=True`. Email contains no more than the brief requires; never logged.
- Verification codes: 6-char alphanumeric, stored hashed, 10-min expiry, 5 attempts, resend cooldown 60s.
- Tenant/branch isolation as in §2; IDOR-proof by always filtering through scoped querysets (404 not 403 on foreign objects).
- API: DRF throttling, pagination max page size, strict serializers with explicit fields, CORS allow-list, secure headers, CSRF n/a for bearer auth (cookies not used for API auth).
- Financial: idempotency keys, atomic ledger writes, webhook HMAC verify + event-id dedupe + timestamp window, append-only ledger/audit (model `save/delete` overrides + DB-level triggers on Postgres).
- Audit log: immutable, no secrets, redaction filter on logged payloads.
- Platform "5-click" navbar is cosmetic; `/platform/login` + APIs enforce auth.

## 8. Technical risks & mitigations
| Risk | Mitigation |
|---|---|
| Scope is enormous | Strict phase gating; STATUS.md tracks done/outstanding; nothing marked done without tests |
| Monime API unknown to me | Provider interface + read official docs before implementing; mock provider only in tests |
| Postgres-only features untestable locally | Tests marked `postgres_only`; run against Neon test branch; SQLite fallback only for logic tests |
| Neon pooled connections vs `select_for_update`/advisory locks | Use transaction-pooling-safe patterns (locks inside a single transaction); direct endpoint for backups/migrations |
| Predictable temp password | Invitation token + expiry + forced change (see §7) |
| Cross-tenant leaks | Central scoped mixin, no raw `Model.objects` in views (lint check), dedicated isolation test suite parametrized over every endpoint |
| SEO for SPA | Prerender/SSR for public routes (phase 5) |
| Restore is destructive | Restore to a *new Neon branch/DB* first, validate, then promote; typed confirmation + platform-admin MFA |
| Double booking | Exclusion constraint + locks + concurrency tests on Postgres |
