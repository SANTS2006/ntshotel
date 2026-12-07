# Hosting NTS Hospitality Hub on Render (free plan, no Docker)

Address: **https://ntshotel.onrender.com**. **Not yet deployed**: the setup was tested on a local production-like copy
only.

## What runs

One web service (`render.yaml`). `daphne` serves the API, the WebSockets, the built website and the public pages
search engines read. `build.sh` installs, builds the website and updates the database. `start.sh` starts the server.

## Before you start

- A Neon database (the pooled and the unpooled address). Set `region:` in `render.yaml` to the Render region nearest to
  it **before** the first deploy.
- **Cloudinary**: required. Render deletes local files at every restart, and uploads are not served from disk.
- **Brevo**: required for invitations and password resets. Verify the sender address in Brevo.
- The code pushed to GitHub.

## Steps

1. Render dashboard: New, Blueprint, choose the repository. Render reads `render.yaml`.
2. Enter the values it asks for (names below). Leave unused ones empty. Never put them in the repository.

   | Name | Needed for |
   |---|---|
   | `DATABASE_URL`, `DIRECT_DATABASE_URL` | the database (required) |
   | `MFA_ENCRYPTION_KEY` | two-step sign-in. A long random value, never changed. Using a database where people already turned on two-step sign-in: use the key that was in force then |
   | `BREVO_API_KEY`, `BREVO_SENDER_EMAIL` | email |
   | `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` | images |
   | `MONIME_ACCESS_TOKEN`, `MONIME_SPACE_ID`, `MONIME_WEBHOOK_SECRET` | online payments (optional, add later). Webhook: `https://ntshotel.onrender.com/api/v1/webhooks/monime/` |
   | `GOOGLE_OAUTH_CLIENT_ID` | guest Google sign-in (optional, add later). Add `https://ntshotel.onrender.com` to its authorised JavaScript origins |
   | `R2_*`, `BACKUP_ENCRYPTION_KEY` | backups. Keep a copy of the key elsewhere |
   | `PLATFORM_CONTACT_EMAIL`, `PLATFORM_CONTACT_PHONE`, `PLATFORM_WHATSAPP` | the contact section |

   Render does not ask for the Monime or Google values. When you have them, add them under the service's
   Environment tab and save; the service redeploys. Until then online payments and Google sign-in are off.

3. Create the first platform administrator. The free plan has no shell, so run this on your computer, with
   `DATABASE_URL` set to the production database for that one terminal:

   ```powershell
   cd backend; .venv\Scripts\python manage.py create_platform_admin you@example.com
   ```

## Check after the first deploy

1. `https://ntshotel.onrender.com/healthz` answers `ok`; the home page loads without a redirect loop.
2. Sign in, reload the page (still signed in), upload an image, and watch a notification arrive.
3. "Forgot your password?": the link in the email starts with `https://ntshotel.onrender.com`.
4. **Visitor addresses.** Sign in, then look at the address recorded in the audit log: it must be your own public
   address. Render does not document which header carries it. The default is `CF-Connecting-IP`, falling back to the
   last `X-Forwarded-For` entry; change `CLIENT_IP_HEADER` if the log shows something else. Sign-in lockout and rate
   limits depend on this.

## Search engines

Built in: title, description, canonical address and social preview on public pages, structured data, `robots.txt`,
sitemaps (one per hotel), and `noindex` on private pages. Ranking cannot be guaranteed, and a site that is asleep
answers search engines slowly.

## Protection against other sites

- Writes to the API that a browser sends from another site are refused, as are WebSockets from other sites.
- CORS allows only the site's own address. Cookies are `Secure` and `SameSite=Strict`.
- Content-Security-Policy runs only the site's own scripts (and Google sign-in), and nobody may frame the pages.

## Limits of the free plan

- The service sleeps after 15 minutes without visitors; the next visit takes about a minute.
- There is no background worker. Email is sent while the request waits. Scheduled jobs (releasing unpaid holds,
  reminders, payment checks, backups, data retention) run inside the web process, **only while it is awake**. A payment
  webhook or reminder can be late. Availability stays correct, since lapsed holds are ignored.
- Rate limits and live notifications live in memory and reset at each restart. Run one instance only.
- 750 free hours a month per workspace. Outbound mail ports are blocked, which does not affect Brevo's HTTPS API.
- Not suitable for a hotel that depends on it all day. A paid instance with Redis, a worker and a scheduler removes
  these limits: set `HAS_CELERY_WORKER=True` and `REDIS_URL`.

A custom domain later: change `FRONTEND_URL`, `BACKEND_URL` and `ALLOWED_HOSTS`, and the address in `render.yaml`.
