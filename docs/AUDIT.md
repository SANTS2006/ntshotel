# Specification audit (2026-12-05)

The master development prompt compared with the code, section by section.

**How this was checked:** the API path list, data models, screens and targeted code searches. Requirements were not
each exercised by hand, so "Done" means the code for it exists and its area has passing tests, not that every detail
was demonstrated. Items under "Not proven" at the end apply to everything that depends on an outside service.

Status: **Done**, **Part** (something is missing, named in the last column), **Missing**.

| § | Area | Status | What is missing |
|---|---|---|---|
| 2 | Technology stack, no Docker | Done | Load balancing is a deployment matter and is not set up or documented |
| 3 | Multi-tenancy and isolation | Done | Custom domains are stored for later only |
| 4 | Hotel onboarding | Part | The platform onboarding form has no logo, colours, description or administrator phone; the hotel edits them later |
| 5 | Hotel websites | Part | Home page has no facilities section |
| 5 | Platform website, hidden sign-in | Done | |
| 6 | Rooms, categories, beds | Done | |
| 7 | Reservations | Part | Guests cannot search by number of rooms, add other guests or add single services; staff cannot give a manual discount. Payment options per hotel built (pay at hotel, deposit, full, non-refundable) |
| 7 | Booking confirmation and receipt to the guest | Part | Confirmation, change, cancellation and refund emails built; no printable booking document |
| 7 | Group bookings | Done | Built 2026-12-05. No single group invoice (each room has its own); no group discount beyond a corporate rate |
| 8 | Customer accounts | Part | Customers cannot edit address, emergency contact, identification, preferences or picture; no loyalty points or favourites |
| 9 | Check-in and check-out | Part | No additional guests recorded at check-in; no check-in confirmation document |
| 10 | Front desk | Part | Room board added (card view of Rooms, with each status) |
| 11 | Housekeeping | Done | |
| 12 | Maintenance | Done | Records are per room, not per asset |
| 13 | Services, restaurant | Part | Services have no per-service tax or booking requirements |
| 14 | Events | Part | No event invoice (receipts exist) |
| 15 | Payments | Part | No upload of transfer evidence; Monime never tried live, including refund payouts and hotel withdrawals |
| 16 | Pricing and folios | Part | No extra-guest, extra-bed or child charges applied by the pricing engine; no service charge percentage |
| 17 | Staff and roles | Part | No staff profile picture; employment status is only active / inactive |
| 18 | Cashiering | Done | |
| 19 | Manager dashboard | Part | Fewer figures than listed (no weekly and monthly revenue, cashier or staff performance cards); two trend charts |
| 20 | Platform administration | Part | Cannot edit a hotel's details, logo or administrators from the screen; no platform-wide bookings, revenue or trends; no subscription plans |
| 21 | Branches | Part | No branch manager field |
| 22 | Payroll | Part | Employees are not notified when paid |
| 23-24 | Inventory and procurement | Done | Restaurant orders do not deduct stock |
| 25 | Reviews | Done | |
| 26 | Notifications and email | Done | Never sent through Brevo for real. Emails show the hotel logo only if it has an https address |
| 27 | WhatsApp | Part | No default message or support hours |
| 28 | Google sign-in | Done | Never tried against Google |
| 29 | QR codes and guest portal | Done | |
| 30 | Promotions and packages | Done | |
| 31 | Backup and recovery | Part | Uploaded images are not backed up; recovery point and time objectives are not written down; no restore history screen |
| 32 | Security | Part | Audit log screen built (read only, no export); dependency vulnerability checks are not set up |
| 33 | Concurrency and performance | Part | The double-booking race is tested on PostgreSQL only; no load test; load balancing not documented |
| 34 | SEO | Part | Public pages prerendered (not yet run behind a real web server); no responsive image sizes; Core Web Vitals not measured |
| 35 | Design | Part | No loading skeletons, toast messages, field placeholders or custom confirmation dialogs (the browser's own is used) |
| 36 | Reports | Done | |
| 37 | Guest relationship | Part | No communication history or repeat-guest recognition |
| 37 | Booking changes | Done | Staff: dates, guest numbers and room before arrival, including unpaid holds; extension and room move during a stay. Guests: their own dates and guest numbers, within limits |
| 37 | Lost and found, complaints | Done | |
| 37 | Hotel settings | Part | No operating hours or languages |
| 37 | Legal and compliance | Part | Guest data access, removal, retention and platform privacy/terms built; no cookie notice; the wording of policies is not written |
| 38-39 | Database and API | Part | Searching and sorting exist on few lists (reservations, guests, audit log) |
| 40-42 | Phases, tests, code quality | Part | No performance tests; security testing is automated tests only, no independent review |
| 43 | Environment and documents | Done | INSTALL.md, ARCHITECTURE.md, DEPLOYMENT.md |

## Not proven

- Monime, Brevo (email, SMS, WhatsApp), Cloudflare R2 and Google sign-in have never been called for real.
- The deployment guide has never been followed on a server.
- Invoices are not fiscal invoices; check with the National Revenue Authority or an accountant.

## Order of work

Built 2026-12-05: reminders, group bookings, guest data access/deletion/retention, platform privacy and terms pages,
prerendering, installation and architecture documents. The rows above include them.

Built next (2026-12-05): booking, refund and salary emails; the audit log screen; changing dates and guests with
repricing; reservation search; price breakdown and booking terms before a guest confirms.

Suggested next, most important first:

1. Try Monime for real with small amounts: a payment, a refund payout and a withdrawal.
2. Extra-guest, extra-bed, child and service charges.
3. Platform administration screens and figures.
4. Customer profile, staff picture, event invoices, interface polish.
