# Implementation status

## Done (tested: 13 passing)
- Phase 1: assessment/architecture (`00-ASSESSMENT-AND-ARCHITECTURE.md`)
- Phase 2 (partial): Django config (env-driven), Celery, Neon-ready DB config, Redis cache, JWT (rotation+blacklist),
  Argon2, login lockout, forced password change, single-use invitation tokens, hashed email-verification code model,
  RBAC (per-tenant roles, 18 seeded system roles), tenant/branch scoping layer, immutable audit log, Brevo mailer.
- Phase 3 (partial): hotel onboarding (tenant + main branch + departments + roles + admin + invite email),
  tenant suspend/activate/deactivate, public hotel profile endpoint, branches/departments CRUD.

## Not started / outstanding
Customer registration + email-verify endpoints, Google OAuth, MFA, Channels/WebSockets, custom roles API,
all of Phases 4-12 (rooms, bookings, payments/Monime, ops, payroll, inventory, reports, backups), the React frontend,
OpenAPI polish, deployment docs.

## Known caveats
- Verified only on SQLite locally; Postgres-only guarantees (exclusion constraints, row locks) must be tested on Neon.
- Monime API details must be checked against its official docs before the payments phase.
- Invite emails contain the temp password (per spec) and pass through the Celery broker; keep Redis private/TLS.

## Phase 4 (rooms) — done, 22 tests passing
Amenity, RoomCategory (custom per tenant, `is_shared` for hostels), Room (all statuses, pricing override, occupancy, extra bed),
Bed (bunk/dorm, only in shared categories), RoomImage upload, RoomBlock (maintenance/out-of-service windows for availability).
Endpoints: /api/v1/{amenities,room-categories,rooms,beds,room-blocks}/, rooms/{id}/set-status/, rooms/{id}/images/.
Relations validated per tenant (`TenantPrimaryKeyField`); DELETE deactivates; status changes audited; branch derived server-side.
Outstanding for rooms: image-type/size limits, public room listing + availability (next phase).

## Phase 6a (availability + reservations) — 33 passing, 1 skipped (Postgres-only concurrency test)
Guest, Reservation (all 10 statuses, unique reference BK-XXXXXXXX), ReservationRoom allocations (room or bed), immutable BookingActivity.
Services: availability search (capacity, blocks, status, live holds, bed-level), create (row locks in pk order, server-side pricing +
tenant tax rate, 15-min online hold), cancel, stale-hold sweep. Postgres exclusion constraints in migration 0002 (btree_gist).
Endpoints: GET /public/hotels/<slug>/availability/, /guests/, /reservations/ (+cancel, activity).
**Unverified:** migration 0002 and the threaded concurrency test have NOT been run (no Postgres here) — run `pytest` against a Neon test branch.
Outstanding: customer accounts + online booking endpoint, modify/extend/room-transfer, group bookings, cancellation fees/policies,
periodic hold-expiry Celery beat task, check-in/out, folios, payments.

## Verified on Neon PostgreSQL: 44 passing, 0 skipped (incl. exclusion-constraint migration + 8-thread concurrent booking test)
Tests use `config/test_settings.py` (DIRECT_DATABASE_URL, no real email/uploads). Use `pytest --reuse-db` to avoid re-migrating Neon (~15 min cold).
## Cloudinary uploads — done (`apps/core/storage.py`; JPEG/PNG/WebP, 5 MB, content-verified).
## Customer accounts + online booking — done
Register (terms version + timestamp, anti-enumeration), hashed 6-char verification code (10 min, 5 attempts, single-use, resend cooldown),
verified-email login gate, POST /public/hotels/<slug>/bookings/ (online hold), GET /my/bookings/.
Outstanding: Google OAuth, password reset, profile endpoints, MFA, then check-in/out, folios, Monime payments, and all later phases + frontend.
## Action needed: DJANGO_SECRET_KEY in .env is only 9 chars; JWT signing warns (<32 bytes). Generate a 50+ char random key.

## Check-in / check-out + folios — done (11 tests on SQLite; Neon full run pending/see below)
`apps/frontdesk`: Folio + append-only FolioLine (charges +, payments -, reversals; unique idempotency key per folio).
Services (atomic, row-locked): check_in (status/early-checkin/housekeeping-readiness gates, room reassignment, folio + room/tax/discount/prepayment lines,
rooms -> occupied), check_out (overstay + late-fee charges, balance must be settled unless an authorised waiver, rooms -> dirty, inventory released, folio closed),
extend_stay (conflict-checked, repriced), transfer_room, add_charge, record_payment (idempotent), reverse_line.
Endpoints: POST /stays/{id}/{check-in,check-out,extend,transfer}/, /folios/ (+charges, payments, reverse), GET /frontdesk/today/.
Perms: checkin.manage (desk), payments.record_cash (cashier payments), payments.refund (waive balance / reverse lines).
Outstanding: PDF invoice/receipt, Monime/provider payments + ledger, early/late policy per category, ID verification fields at check-in, notify housekeeping (Phase 8).

### Neon verification of check-in/out + folios: PENDING
2026-12-04: Neon runs failed on network (dropped connection, then DNS resolution failures), not on assertions.
Last good Neon run: 44 passed (before frontdesk). Re-run when the connection is stable: `cd backend; pytest --create-db --reuse-db`

## Phase 7a (payments) — done on SQLite (68 passing, 1 Postgres-only skipped)
`apps/payments`: Payment (never deleted), Receipt + PDF, WebhookEvent replay protection. Manual cash/transfer payments (idempotent, reference
required for non-cash), Monime hosted checkout (official docs, caph.2025-08-23): server-decided amount (deposit_percent), one pending checkout
per booking, signed webhook (`timestamp_rawBody`, HMAC-SHA256 base64, 5 min window), status re-fetched from Monime, amount/currency/reference
check, late money flagged `needs_review`, reconciliation + hold-expiry Celery beat tasks.
Endpoints: /payments/ (+receipt PDF), /my/bookings/{id}/pay/, /my/receipts/{id}/, /webhooks/monime/, /payments/monime/return/<ref>/.

### To go live with Monime
Set MONIME_ACCESS_TOKEN, MONIME_SPACE_ID, MONIME_WEBHOOK_SECRET (all EMPTY now); register webhook https://<host>/api/v1/webhooks/monime/ with HS256
and events checkout_session.*; set tenant settings online_payments_enabled=true. NOT yet tested against the real Monime sandbox.
Limits: SLE/USD only; Monime documents no refund API; ES256 webhooks not supported.
All hotels' money currently lands in the platform's one Monime space (optional per-tenant settings.monime_financial_account_id).

Outstanding: cashier shifts, refunds/cancellation fees, invoices PDF, review queue UI for needs_review, tenant settings API.

## Phase 8 (part 1) — done on SQLite (74 passing, 1 Postgres-only skipped)
`apps/operations`: housekeeping (auto task at check-out/transfer, assign/start/complete/inspect, one open task per room, staff see own),
maintenance (critical faults block sales until closed; cost/materials/image), service catalogue, service requests (charged to folio once),
QR codes (printable PDF) + public guest portal (orders require the current stay's booking reference; no guest data exposed).
Endpoints: /housekeeping/, /maintenance/, /services/, /service-requests/, /qr-codes/, /public/qr/<token>/.
Phase 8 outstanding: restaurant menu/kitchen tracking, events/venues, real-time notifications (Channels), lost & found, complaints.
Phase 7 still outstanding: cashier shifts, refunds/cancellation fees, invoice PDF.
Tests use database name `test_hostel_pms`. Run only one Neon test run at a time.

## Phase 8 (part 2) + cashier shifts — done on SQLite (79 passing, 1 Postgres-only skipped)
- `apps/cashiering`: open/close shift (one open per cashier), expenses and cash refunds (append-only), expected balance derived from cash
  booking, restaurant and event payments, discrepancy, manager approval (never one's own); cashiers see only their own shifts.
  Endpoint: /shifts/ (+movements, close, approve).
- `apps/restaurant`: menu (hotel level), orders with menu-side pricing, kitchen statuses, pay or charge to a checked-in room's folio.
  Needs tenant setting restaurant_enabled=true. Endpoints: /menu/, /orders/ (+set-status, pay, charge-to-room).
- `apps/events`: venues, public inquiry form, quotations by email, bookings without overlap (plus Postgres exclusion constraint), payments
  capped at balance. Endpoints: /venues/, /event-inquiries/, /events/, /public/hotels/<slug>/{venues,event-inquiries}/.
- `apps/guestcare`: lost and found, complaints (staff + customer), in-app notifications (only new event inquiries and customer complaints
  create them so far). Endpoints: /lost-items/, /complaints/, /my/complaints/, /notifications/.

Limits:
- Cash taken without an open shift is not counted in any shift; receptionists can take cash but have no `shifts.manage` by default.
- Restaurant and event payments are manual only, with no receipt, reversal or refund. Reversing a folio's restaurant charge does not
  reopen the order.
- No table management, kitchen display stream or real-time delivery (Channels not started).

## Phase 9 (staff, HR, payroll, inventory, procurement) — done on SQLite (85 passing, 1 Postgres-only skipped)
- `apps/hr`: staff API (create/update/deactivate/reactivate/resend invite). Nobody can grant or manage a role holding sensitive permissions
  they lack, or edit themselves. Employee records, clock in/out, leave (never self-approved).
  Endpoints: /staff/, /employees/, /attendance/, /leave-requests/, /my/{clock-in,clock-out,leave}/.
- `apps/payroll`: immutable salary history with configurable components, one-off adjustments (bonus, overtime, loan recovery), preview ->
  submit -> approve (not by the preparer or anyone who added an adjustment) -> record payment, payslip PDF, in-app notice, own-slip access.
  Hotel-level accounts only. Endpoints: /salaries/, /payroll-periods/, /payslips/, /my/salary/, /my/payslips/<id>/pdf/.
- `apps/inventory`: suppliers and balances, branch stock changed only through append-only movements, low-stock notices, purchase request ->
  approval (not by requester) -> partial/full receipt -> supplier payment capped at goods received.
  Endpoints: /suppliers/, /inventory-items/, /purchases/.
- Fixed: booleans missing from form/multipart requests were read as `false` across the whole API (`apps/core/apps.py`).

Not done: statutory tax/pension tables (enter them as components), pro-rating for joiners/leavers or unpaid leave, leave balances,
staff rota/shift scheduling, separate payroll receipts and payroll reports, general expense records and approval, inventory reports,
automatic stock deduction from restaurant/minibar sales, custom roles API.

### Neon status (2026-12-04): NOT VERIFIED since the 44-test run
Both reruns failed in connection setup (DNS lookups of the Neon host failing intermittently, dropped connections), so no test body ran.
A probe showed most connections succeeding with occasional DNS failures and a 41 s drop. All migrations added since then, including the
venue exclusion constraint, have not been applied on Postgres by a completed run.

OpenAPI: the schema generates, but drf-spectacular reports 29 distinct errors (mostly hand-written APIViews with no declared serializer), so /api/docs/ is incomplete for those endpoints.

## Cash, sales and notification gaps — closed (SQLite)
- Every cash entry (bookings, restaurant, events) now needs the staff member's open shift at that branch and is linked to it.
  Receptionists have `shifts.manage` (migration updates existing hotels).
- Restaurant and event money is one append-only ledger (`cashiering.SalePayment`) with receipt numbers and PDFs, reversal (mistaken entry;
  cash only while that shift is open) and full or partial refund (cash comes from the refunder's drawer). Needs `payments.refund`.
  Endpoints: /sale-payments/ (+reverse, refund, receipt). Previous payment rows are migrated.
- Notifications cover bookings, payments, requests, faults, task assignment, kitchen orders, leave, payroll, purchases, shifts, reviews;
  pushed live over WebSocket: POST /notifications/ws-ticket/ then connect to /ws/notifications/?ticket=... (single use, 30 s).
  Serve with `daphne config.asgi:application`; production needs REDIS_URL.
Still open: booking (room) refunds and cancellation fees have no workflow beyond a manual drawer refund entry; no email/SMS/WhatsApp
notification preferences.

## Phase 10 (promotions, reviews, reports, backups) — done on SQLite (97 passing, 1 Postgres-only skipped)
- `apps/marketing`: promo codes (percent/fixed, dates, min nights/amount, room categories, usage limit) applied server-side at booking;
  public offers; verified-stay reviews with moderation, hotel response, reporting. /promotions/, /reviews/, /my/reviews/,
  /public/hotels/<slug>/{offers,reviews}/.
- `apps/reports`: /reports/ and /reports/<name>/?start&end&group&branch&export=json|csv|xlsx|pdf. Bookings, occupancy/ADR/RevPAR, room
  performance, cash-basis financial summary, attendance, payroll, housekeeping, maintenance, stock, purchases, complaints, requests.
- `apps/backups`: encrypted logical backups (platform or one hotel), checksum + decrypt verification, retention, nightly Celery beat task,
  platform-admin API /platform/backups/. Restore is CLI only, into an empty migrated database:
  `python manage.py restore_backup <file> --confirm RESTORE`.

Backups, before relying on them: set BACKUP_ENCRYPTION_KEY and store a copy elsewhere; R2 needs `pip install boto3` (NOT installed) and
the R2_* variables; the R2 path has never run against real R2. Uploaded files (Cloudinary) are not included. RPO is up to 24 h with the
nightly task (use Neon point-in-time restore for less); RTO has not been measured by a drill.
Not done: packages/bundles, seasonal/weekend/holiday/corporate rates and the rest of the pricing engine, dashboards, profit-and-loss
accounting, staff performance and department activity reports, single-hotel restore.

## Refunds, pricing, dashboards, profit and loss, API docs, frontend (2026-12-04)
SQLite: 117 passing, 1 Postgres-only skipped. Items listed as open or not done above that appear here are superseded.

**Cancellations and refunds**
- Hotel policy at GET/PUT /hotel/policies/ (free days, late-cancel %, no-show %; default: no fees). Fees apply to confirmed and part-paid
  bookings, including unpaid staff bookings; unpaid online holds cancel free. Waiving needs `payments.refund` and a reason.
- /reservations/<id>/{cancellation-quote,cancel,no-show,refunds}/; guests use /my/bookings/<id>/cancel/.
- Refunds are append-only records (`payments.BookingRefund`). Cash comes out of the refunder's open drawer. Mobile money, bank and card
  money must be sent by staff outside the system and recorded with its reference (Monime documents no refund API).

**Pricing**
- /rate-rules/ (season, weekend, holiday; percent, amount or fixed price; highest priority wins, no stacking) and /packages/.
- Prices are fixed per night when booked; extensions and overstays use current rules.
- Not done: corporate, long-stay and occupancy-based rates.

**Dashboards and profit and loss**
- /dashboard/ (staff by role, platform admin, guest). /reports/profit-and-loss/ and /expenses/ (void, never delete).
- P&L is a management report, not audited accounts: no depreciation or income tax. Stock is valued at weighted average cost from
  purchases made from now on; older stock has no cost and is flagged in the report note.

**API docs:** /api/docs/ generates with 0 errors and 0 warnings; `apps/core/tests/test_schema.py` keeps it so.

**Frontend** (`frontend/`, React + TypeScript + Tailwind; `npm run dev`, `npm run build`)
- Sign-in, activation, password change, role-based dashboard, reservations with check-in/out, folio, payments, cancel and refunds,
  cashier shift, reports with export, cancellation policy, list/create/action screens for the other modules, live notifications,
  platform hotel screens, public hotel site (3D header), guest register/book/cancel/review, QR portal.
- Local demo with no external services: `python demo.py seed` and `python demo.py run` in backend/, then `node frontend/demo-web.mjs`.
  Test logins are in backend/demo.py.
- Checked in a browser: owner sign-in, dashboard, cancel then cash refund, profit and loss, shift totals, guest booking, platform
  dashboard, phone width. NOT clicked through: check-in/out and payments from the UI, registration and activation emails, the module
  screens, QR portal, live notifications, report downloads, new-reservation dialog. There are no frontend automated tests.
- No screens yet for: tenant branding/settings, custom roles, departments, amenities, room images and other uploads, room blocks,
  attendance, staff self-service (clock-in, leave, payslips), salaries and payslips, guest complaints and receipts, Google sign-in.
- Tokens are kept in sessionStorage; moving the refresh token to an HttpOnly cookie is recommended before production.
- The 3D header chunk is large (about 243 kB gzipped) and loads only on the public hotel page.

**PostgreSQL:** the earlier full run found that extending a stay failed on PostgreSQL (row lock across a nullable join), which SQLite
hides. Fixed in `apps/frontdesk/services.py`.
The fix has not yet been confirmed by a completed run on PostgreSQL.

## Open items from the last list, and account security (2026-12-04)
Items listed as open or not done above that appear here are superseded.
Local SQLite: 147 backend tests passing, 1 PostgreSQL-only skipped. Frontend: 61 tests passing, build passes.

**Closed**
- Pricing: corporate accounts, long-stay and occupancy rules. Rules compete by priority (no stacking). Corporate rates are a
  discount only: no credit or invoicing.
- Profit and loss: fixed assets with straight-line depreciation and disposal; optional income tax *estimate*
  (hotel setting `income_tax_rate_percent`). It is still a management report, not audited accounts.
- Mobile money refunds can be sent through Monime's Payout API (/refund-payouts/, requester cannot approve). Off until the
  platform sets the hotel's `monime_payouts_enabled` and `monime_financial_account_id` (PATCH /tenants/{id}/ `settings`,
  which replaces the whole object; there is no screen). Bank and card refunds are still sent by staff. Never run against
  real Monime.
- Screens: hotel branding and settings, custom roles, departments, amenities, room blocks, image uploads, clock in/out,
  leave, salaries, payslips, payroll adjustments, guest receipts and complaints, Google sign-in, QR code printing.
- Frontend automated tests (`npm test`); run `npm run schema` after any API change.

**Account security**
- Password reset by emailed single-use link (30 minutes, same answer for unknown accounts). It does not remove two-step
  sign-in and does not revive an expired invitation.
- Changing or resetting a password ends existing sessions. "Sign out everywhere" revokes refresh tokens; access tokens
  already issued last up to JWT_ACCESS_MINUTES. Deploying this signs everyone out once.
- Two-step sign-in (authenticator app, 8 recovery codes), also required after Google sign-in. Managers can reset a staff
  member's; for an owner or platform admin: `python manage.py reset_two_step <email> --hotel <code>`.
  Optional for everyone: it cannot yet be made compulsory for a role. `/django-admin/` does not ask for the code.
- Profile editing (name, phone) at /account.
- Set MFA_ENCRYPTION_KEY before anyone enrols, and keep it stable. GOOGLE_CLIENT_ID enables Google sign-in.

**Clicked through in a browser (local demo)**
Check-in, check-out, payments, new booking, room move, guest registration with emailed code, staff invitation and activation,
QR guest request, live notification, report and payslip downloads, logo and room photo upload, custom role, clock in/out,
salary and payroll submission (self-approval refused), password reset, two-step sign-in. Every module screen and create form
opened without errors; most of those forms were not submitted.
Fixed from this: salaries listed an internal ID instead of a name; several screens appeared for people the API refused;
QR codes had no print button; the demo did not blank MONIME_ACCESS_TOKEN.

**Not verified:** Google sign-in against Google, anything against live Monime, Brevo or R2.

**Still open:** compulsory two-step per role, notification preferences and SMS/WhatsApp, invoice PDF, review queue for
`needs_review` payments, staff rota and leave balances, staff performance and department reports, inventory reports,
single-hotel restore, deployment guide, HttpOnly cookie for the refresh token.

## Billing and workforce (2026-12-04)

- Invoice PDF for staff and guests: pro forma, interim, final, or statement for a booking that will not happen.
- Review queue for flagged payments: they list first; "Mark reviewed" records the decision and never moves money.
- Staff rota (overlaps, including overnight, and approved leave are refused) and yearly annual/sick leave limits.
- Reports: stock movements, staff performance, department activity.

Tests (SQLite): 158 passed, 1 skipped; frontend 63 passed; build, schema and migration checks clean.
Browser-checked on demo data: rota add and overlap refusal, invoice download, My work, leave settings, payments list,
the three reports. Not seen in the browser: "Mark reviewed" (the demo has no flagged payment) and a stock movement
report with rows (the demo has no stock). Both are covered by backend tests.

**Limits:** leave is counted in calendar days; invoices have no tax registration number or legal sequential numbering;
staff performance is activity counts, not a rating.

**Still open** (replaces the list above): compulsory two-step per role, notification preferences and SMS/WhatsApp,
single-hotel restore, deployment guide, HttpOnly cookie for the refresh token.

## Leave, invoices, reviews, sign-in rules, deployment guide (2026-12-04)

Closes the three limits of the previous section.

- Leave is counted in working days: hotel rest days (default Saturday and Sunday), a different pattern per employee,
  and public holidays the hotel enters. Approved leave keeps the dates it was approved with.
- Invoices are numbered per hotel without gaps, frozen once issued (at check-out or when a cancellation fee is
  charged), carry the tax registration number, and are corrected only by numbered credit notes.
- Managers record performance reviews (four ratings, 1 to 5); staff read and acknowledge them.

Next phase:

- A role can require two-step sign-in; holders can do nothing else until it is on.
  `REQUIRE_PLATFORM_ADMIN_TWO_STEP` does the same for platform administrators.
- The refresh token is an HttpOnly SameSite=Strict cookie; the access token is held in memory only.
- `create_platform_admin` command (Django's `createsuperuser` crashed with this account model).
- `docs/DEPLOYMENT.md`.

Tests (SQLite): 173 passed, 1 skipped; frontend 68 passed; build, schema and migration checks clean.
Browser-checked on demo data: invoice at check-out, credit note, PDFs, review and acknowledgement, require two-step,
session restored after reload, no token readable by page scripts. The deployment guide has not been run on a server.

**Limits:** invoice numbering has not been checked against any tax authority's rules; profit and loss is built from
folio lines and does not reflect credit notes; a credit note moves no money; stays checked out before this change get a
number when their invoice is first downloaded; one browser holds one signed-in account at a time.

**Still open** (replaces the list above): notification preferences and SMS/WhatsApp, single-hotel restore.

## Sign-out, credit notes, notifications, single-hotel restore, public websites (2026-12-05)

Fixes from the previous list:

- Unexpected sign-out. Two causes addressed: session refresh shared the 10-per-minute sign-in limit and a refusal was
  treated as sign-out; and a reply lost in a reload left the browser with a spent token. A just-spent token is now
  accepted once within `REFRESH_REUSE_SECONDS` (20) if its replacement was never used. The one observed sign-out
  could not be reproduced, so neither cause is proven to be it.
- Profit and loss includes credit and debit notes; a credit note can be refunded up to its amount. A booking checked
  out with an unpaid balance can now be settled.
- Invoices follow what the GST Act 2009 text asks of them: debit notes, buyer details, one original (later copies are
  marked), room to record a fiscal number.

Built:

- Notification copies by email, SMS and WhatsApp (Brevo), chosen per kind, off by default. Phone numbers are
  confirmed by texted code; paid messages have a daily limit; each delivery's status is recorded.
- `restore_hotel` command: brings back one hotel's missing records, previews by default, never overwrites or deletes.
- Platform website at `/` (sign-in by five clicks on the empty part of the bar), hotel pages (rooms, room details
  with a 90-day calendar, about, gallery, questions, contact, six policies), a website editor, gallery photos,
  per-page titles and social/structured data, robots.txt and per-hotel sitemaps.

Tests (SQLite): 206 passed, 1 skipped; frontend 72 passed; build, schema and migration checks clean. Neon: see the
latest run. Browser-checked on demo data at desktop size, and the platform home and room list at phone width.

**Limits:**

- Invoices are **not fiscal invoices**: Sierra Leone appears to require an NRA-approved Electronic Cash Register, and
  the ECR regulations' prescribed particulars were not obtained. Confirm with the NRA or an accountant.
- The first PDF download takes the "original", even when staff download it to look.
- Brevo email, SMS and WhatsApp have never been called for real. "Sent" means Brevo accepted the message.
- No server-side rendering or prerendering: link previews that do not run scripts show only the default title.
- Policy pages are empty until the hotel writes them, yet guests are asked to accept the terms and privacy policy.
  The platform itself has no privacy policy or terms page.
- Public images are not resized (no responsive image sizes), and Core Web Vitals were not measured.
- Platform pricing and contact details come from environment settings and are blank until set.

**Still open from the specification, as far as checked:** booking, check-in and check-out reminders; group bookings (a
booking can hold several rooms, but there is no group record or rooming list); guest data access/deletion and retention; prerendering; installation and architecture documents.

## Reminders, groups, guest privacy, platform pages, prerendering, documents (2026-12-05)

This closes the "Still open" list above. The full comparison with the specification is in [AUDIT.md](AUDIT.md).

- Booking, check-in and check-out reminders from 08:00 hotel time, each sent once; switches in Settings.
- Group bookings: group record, one reservation per room, rooming list with CSV, one payment shared between rooms,
  add rooms, rename occupants, cancel.
- Guest privacy: customers download their data or ask for removal; hotel-wide managers approve or refuse; optional
  retention period (6 months or more). Money records, issued invoices, the audit log and old backups keep what they had.
- Platform privacy policy and terms pages, written by the platform administrator; empty until then.
- Public pages prerendered by Django into the built `index.html`.
- `docs/INSTALL.md` and `docs/ARCHITECTURE.md`.

Tests (SQLite): 223 passed, 1 skipped; frontend 72 passed; build and migration checks clean. Browser-checked on demo
data: group creation and rooming list, guest privacy refusal, the customer's data section, the platform pages editor.

**Neon:** the run of 2026-12-05 was spoiled by the database's address failing to resolve; run it again before relying on
PostgreSQL behaviour for anything added since.

**Limits:**

- The web server configuration for prerendering has not been run on a real server.
- Reminder, removal and invitation emails have never been sent through Brevo.
- The install guide's commands were checked against the code, not followed on a clean machine.
- Removing a guest does not reach text staff typed elsewhere (for example a folio line description or a lost-property
  description).

## Booking emails, audit log, booking changes, search, price and terms (2026-12-05)

- Guests are emailed when a booking is confirmed, changed, cancelled or refunded (one email to a group's organiser);
  staff are emailed when their salary is recorded as paid.
- Audit log screen: filters by action, user and date; hotel and branch limits apply; read only.
- Dates and guest numbers of a confirmed booking can be changed before arrival. Nights already booked keep their
  price, new nights are priced at current rates, a promo discount is dropped if the stay no longer qualifies, and
  money paid above the new total becomes refundable.
- Reservations can be searched by name, phone, email or part of a reference, and by arrival date.
- Online booking shows each night, extras, discount, tax and total with the terms; the guest must accept them. The
  server refuses the booking if the price or terms moved, and keeps the accepted words on the booking.

**API change:** `POST /public/hotels/<slug>/bookings/` now requires `accept_terms`, `terms_version` and
`expected_total` (from `POST /public/hotels/<slug>/quote/`).

**Limits:** no email has been sent through Brevo for real. Only staff can change a booking, and not an unpaid online
hold. The rooms of a booking cannot be swapped before arrival.

## Booking changes by guests, room swaps, payment options, hotel withdrawals (2026-12-05)

- Guests change the dates and guest numbers of their own booking after seeing the new price. Closed online once a
  cancellation fee applies, for non-refundable, group and corporate bookings, and for adding nights to a booking already
  paid towards. Each hotel can switch it off.
- Unpaid online holds can be changed by the guest or staff. Changing does not give more time to pay.
- Staff swap a booking's room or bed before arrival; the agreed price stays.
- Payment options per hotel (Settings): pay at hotel, deposit, full, non-refundable with an optional saving. A hotel
  that ticks none behaves as before. A guest may have two unpaid pay-at-hotel bookings waiting.
- Withdrawals: the platform gives each hotel its own Monime financial account (Hotels, Payment account) and switches
  withdrawals on. The hotel owner (new permission `payments.withdraw`, existing owner roles updated by migration) sends
  money to mobile money with their password, and their two-step code if they use one. Everyone who may withdraw is
  emailed. See ARCHITECTURE.md for how the available amount is worked out.

**Migrations:** accounts 0008, reservations 0011, payments 0008.

**Limits:**

- Monime has never been called for real. Payouts, and whether checkout money really lands in the account given, must be
  confirmed with small live amounts first.
- The available amount is this system's record, not a Monime balance, and Monime's charges are not deducted. Payments
  taken before this change, or before a hotel had its own account, are not counted.
- Refunds sent by payout and withdrawals do not lock each other; if both ask for the same money Monime refuses one.
- A withdrawal with an unknown outcome older than 23 hours blocks further ones until it is linked to its Monime payout.
- No platform fee or commission is taken from withdrawals (decided 2026-12-05: none for now).
- Only one person is needed for a withdrawal (refunds by payout need two).

## Render hosting, NTS Hospitality Hub name and logo, search engines (2026-12-05)

- One Django service serves the API, WebSockets and website: `render.yaml`, `build.sh`, `start.sh`, [RENDER.md](RENDER.md).
- On Render, links in emails and elsewhere use https://ntshotel.onrender.com; localhost values are ignored.
- Writes and WebSockets from other sites are refused; Content-Security-Policy added; visitor address taken from the proxy.
- Name NTS Hospitality Hub and the supplied logo (icons and social preview image in `frontend/public/`).
- Structured data, default preview image, `noindex` on private pages, staff screens loaded on demand.

**Limits:** never deployed to Render. Signed-in screens not checked by eye under the new security headers. The proxy
header for visitor addresses must be confirmed after deploy. Free-plan limits are listed in RENDER.md.

## Frontend redesign, several roles per person, simpler sign-in (2026-12-05)

- New design system, navy sidebar shell, dashboards with charts, card and board views for modules, new public pages.
- A person can hold several roles and works in one at a time (`POST /api/v1/auth/switch-role/`). Only the active role
  grants anything; screens outside it are not opened. Assign with Staff accounts > Change roles.
- Who may manage someone, two-step sign-in and withdrawal alerts consider every role the person holds.
- Sign-in has no hotel field: the hotel comes from the link followed, else from the account. An email with accounts
  at several hotels (same password) is asked which one. Password reset without a hotel mails each account.
- Placeholders on typed fields, show/hide on password fields.
- `auth/refresh/` answers 401, not 500, to an expired or foreign cookie.
- Migration `accounts.0009_user_roles`.

**Limits:** switching applies to the account, so every signed-in device follows. In-app notifications reach the active
role only. Table sort and filter work on the loaded page. Inter is not bundled (the system font is used).

## Profile pictures, guest area, dark mode, loaders, Neon (2026-12-05)

- Everyone can upload, change or remove their picture on the account page (`POST`/`DELETE /api/v1/auth/me/avatar/`).
  It is cropped to a 512 px square JPEG (photo metadata is dropped) and stored through the configured image storage
  (Cloudinary, or local disk without credentials). Shown in the top bar, sidebar, account page, staff and guest lists
  and reservations.
- Profile menu: name, email, role, role switching, your account, sign out. The same sits at the foot of the sidebar.
- Guests have their own area at `/app`: dashboard, bookings, receipts, problems and requests, profile.
  `/hotels/<slug>/my-bookings` (used in emails) leads there.
- Light and dark mode: follows the device until chosen, remembered per browser (`public/theme.js`, `lib/theme.ts`).
- Logo loaders for pages, tables and parts; a "Signing you out" screen while the server answers.
- Neon: all migrations applied; the database holds no accounts yet. Create the first platform administrator with
  `python manage.py create_platform_admin <email>`.

**Limits:** local `db.sqlite3` was empty, so nothing was carried over. Dark mode was checked by eye on the main screens
only, not every module. The local demo and the automated tests use throwaway SQLite databases on purpose, and the
profile picture upload was not tried against the real Cloudinary account.

## Sign-out destination and website links (2026-12-05)

- Signing out lands on the website of the hotel signed out from (`/hotels/<slug>`); platform administrators land on `/`.
  An expired session or a password change still goes to the sign-in form.
- Every sign-in related form has a button to that website. Activation and reset emails now carry `hotel=<slug>`.

## Contact, feedback, email templates and PWA

- **Contact form** on the platform website and on every hotel website (name, email, phone, message, "I agree" consent box, privacy note). Throttled, no sign-in. A WhatsApp click-to-chat button sits beside it.
- **Feedback** (rating, topic, message) from the "Give feedback" link in each site footer. Platform-site feedback goes to the platform admin inbox. Hotel-site feedback goes to that hotel's admins and to the platform admin.
- **Inboxes**: "Website messages" and "Feedback" under the Platform group for platform admins; "Contact messages" and "Feedback" under the Hotel group for people with `settings.manage`. A hotel only ever sees its own messages.
- **Email templates**: every email is wrapped in the platform's look, or the hotel's own (colour, logo, address, phone, email, website).
- **PWA**: manifest, service worker and offline page (production build only). The service worker never caches the API, sockets, media or pages.
- **Configuration names**: `MONIME_ACCESS_TOKEN` (was `MONIME_API_KEY`) and `GOOGLE_OAUTH_CLIENT_ID` only; no Google client secret is used.
- **Not verified live**: Brevo delivery, WhatsApp numbers (set in hotel/platform settings), and the installed-PWA experience on a real device.

## Hotel branding, installable app

- Onboarding and editing a hotel (platform admin → Hotels) take a logo and a primary and secondary colour from a full colour picker. The same picker is in the hotel's own Settings.
- A hotel's colours, name and logo theme its website, its system, sign-in pages and loaders. With no logo the hotel's first letters are shown. No NTS Hospitality Hub name or mark appears inside a hotel's pages.
- Website and system are linked both ways for signed-in people; every sign-in page's website button goes to that hotel's site (or the platform's).
- Each hotel serves its own web app manifest and home-screen icon (`/api/v1/public/hotels/<slug>/manifest/`), so installing from a hotel's site installs that hotel. An "Install" button appears where the browser allows it; iPhones get Add to Home Screen steps.
- The service worker is active in the production build only, so install is available after deploying.
