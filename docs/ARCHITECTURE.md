# Architecture

How the system is built today. [00-ASSESSMENT-AND-ARCHITECTURE.md](00-ASSESSMENT-AND-ARCHITECTURE.md) is the plan
written before the code and differs from it in places; [STATUS.md](STATUS.md) and [AUDIT.md](AUDIT.md) say what is
finished.

## Parts

```
Browser (React, TypeScript, Tailwind, Vite)
   | HTTPS, one domain
nginx -- static front end
   |  \-- public pages, /api, /ws ----> Django 5 + DRF + Channels (Daphne)
                                            |         |          |
                                       PostgreSQL   Redis   Celery worker + beat
Outside: Brevo, Monime, Cloudinary (images), Cloudflare R2 (encrypted backups), Google sign-in
```

One Django project split into apps. No Docker.

| App (`backend/apps/`) | Holds |
|---|---|
| `core` | base models, tenant scoping, permissions, API helpers |
| `accounts` | users, roles, sign-in, two-step, invitations, Google |
| `tenants` | hotels, branches, settings, public website, sitemaps, prerendered pages |
| `rooms`, `reservations`, `frontdesk` | rooms and beds; bookings, groups, reminders; check-in, folios |
| `payments`, `cashiering` | payments, receipts, invoices, refunds, Monime; cashier shifts |
| `marketing` | pricing rules, promotions, packages, corporate accounts, reviews |
| `operations`, `restaurant`, `events` | housekeeping, maintenance, services, QR; orders; venues |
| `hr`, `payroll`, `inventory`, `reports` | staff; pay; stock and procurement; reports and expenses |
| `guestcare`, `notifications` | complaints, lost property, in-app notices, guest privacy; email, SMS, WhatsApp |
| `audit_logs`, `backups` | the audit trail; backup, verify, restore |

## Keeping hotels apart

All hotels share one database. Every hotel-owned row has a `tenant`; branch-owned rows also have a `branch`
(`core/models.py`).

- Views reach data only through `core/scoping.py` (`scope_queryset`, `TenantScopedViewSet`). Another hotel's record is
  "not found", not "forbidden".
- `tenant` and `branch` are set by the server and are not accepted from the client.
- Related ids in a request go through `TenantPrimaryKeyField`, so another hotel's room or guest cannot be attached.
- A user tied to a branch sees only that branch. A user with no branch sees the whole hotel.
- The signed-in user's hotel comes from their record. Public addresses name the hotel by its short name (slug).
  Custom domains are stored but not used yet.

New code that reads hotel data must use these and needs a test with two hotels.

## Who may do what

Permissions are named strings (`accounts/rbac.py`) bundled into roles per hotel. Each view states what it needs and
refuses by default. The platform administrator belongs to no hotel. The front end hides what a person cannot use, but
only the server's check counts.

## Signing in

A short-lived access token is held in the page's memory. The refresh token is in an HttpOnly, `SameSite=Strict` cookie,
rotated on use, so the front end and API must share a site. Passwords are hashed with Argon2. Invitation, reset and
verification codes are stored hashed, expire and work once.

## Bookings and money

- Prices and totals are computed on the server (`reservations/services.py`, `marketing/pricing.py`) and stored per
  night, so later price changes do not move an existing booking.
- Booking locks the rooms inside a transaction; on PostgreSQL an exclusion constraint also refuses overlapping stays.
- Online bookings hold a room for 15 minutes awaiting payment.
- A group booking is a record over ordinary reservations, one per room.
- Money is `Decimal`. Payments, folio lines, receipts, invoices and refunds are added, never edited or deleted;
  corrections are new entries or credit and debit notes. Payments carry idempotency keys.
- A provider's payment is believed only after the server confirms it with the provider.
- Invoices are not fiscal invoices.

Business rules live in `services.py` (or a feature module); views translate requests and errors.

## Background work

`CELERY_BEAT_SCHEDULE` in `config/settings.py`: release unpaid holds, reconcile payments, guest reminders, guest data
retention, nightly backup. Messages are queued only after the database change commits. Without Redis, tasks run in the
request and nothing is scheduled.

Live notifications use a WebSocket at `/ws/notifications/`.

## Personal data

`guestcare/privacy.py`: export, removal on approval, and retention. Removal strips identity from the guest, their
account and free text, and keeps bookings, money records and the audit log. Invoices already issued and existing
backups keep the old details. The audit log should hold ids, not names.

## Public pages

The app runs in the browser. For the public addresses, `tenants/prerender.py` puts title, social tags, structured data
and plain content into the built `index.html` before sending it. Text typed by hotels is escaped.

## Front end

`frontend/src`: `App.tsx` (routes), `pages/` (screens), `modules.tsx` (screens that are a list plus forms, described as
data), `components/ui.tsx` (shared parts), `lib/api.ts` (requests and tokens). A test checks the addresses and fields
the screens use against `src/test/schema.json`, generated from the API.

## Hotel withdrawals

Each hotel's online payments are sent into its own Monime financial account, set by the platform administrator only,
and each payment records which account it went to. Available to withdraw = payments recorded into the current account
- refunds sent by payout - earlier withdrawals (finished or still open) - money still owed back to guests.
A withdrawal is a Monime payout with the withdrawal id as its idempotency key; an outcome that is not known is treated
as sent. Code: `apps/payments/withdrawals.py`.
