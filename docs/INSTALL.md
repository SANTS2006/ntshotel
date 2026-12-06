# Installation and local development

No Docker is used. For a production server see [DEPLOYMENT.md](DEPLOYMENT.md); for how the system is put together see
[ARCHITECTURE.md](ARCHITECTURE.md). Commands below are for Windows PowerShell; on Linux or macOS use
`.venv/bin/python` instead of `.venv\Scripts\python`.

## What you need

- Python 3.13
- Node.js (current LTS or newer) and npm
- For real data: a PostgreSQL database (this project uses Neon)
- Optional locally: Redis (or a compatible server)

## 1. Try it with sample data (no accounts needed)

This uses a throwaway SQLite database and switches every outside service off.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python demo.py seed
.venv\Scripts\python demo.py run
```

In a second terminal:

```powershell
cd frontend
npm install
node demo-web.mjs
```

Open `http://localhost:5183`. The demo hotel is at `/hotels/demo-hotel`. The sample sign-ins are at the top of
`backend/demo.py`. Emails are not sent; they are written to `backend/demo_outbox.html`.

## 2. Your own setup

```powershell
Copy-Item backend\.env.example backend\.env
```

Fill in `backend\.env`. Never commit it. The least you need locally:

| Setting | Value |
|---|---|
| `DEBUG` | `True` locally only |
| `DJANGO_SECRET_KEY` | 50 or more random characters |
| `DATABASE_URL` | Neon pooled connection string (leave empty for SQLite) |
| `DIRECT_DATABASE_URL` | Neon unpooled string; used for migrations and tests |
| `REDIS_URL` | leave empty if you have no Redis |
| `FRONTEND_URL` | `http://localhost:5173` |

SQLite is for trying things out. The guarantee against double booking under load needs PostgreSQL.

### Create the tables and the first administrator

```powershell
cd backend
.venv\Scripts\python manage.py migrate
.venv\Scripts\python manage.py create_platform_admin you@example.com
```

The password is typed at a prompt. Use this command, not Django's `createsuperuser`. If `migrate` fails through the
pooled address, set `DATABASE_URL` to the unpooled one for that one command.

### Run it

```powershell
.venv\Scripts\python -m daphne -p 8000 config.asgi:application
```

```powershell
cd frontend
npm run dev
```

Open `http://localhost:5173/login` and sign in with the hotel field empty. If port 8000 is taken, run the API on
another port and set `BACKEND_URL` before `npm run dev`:

```powershell
$env:BACKEND_URL = "http://127.0.0.1:8020"
```

### Background work

Without `REDIS_URL`, background jobs run inside the web request and scheduled jobs (reminders, nightly backup,
releasing unpaid bookings, data retention) do not run. With Redis, set `CELERY_TASK_ALWAYS_EAGER=False` and start:

```powershell
.venv\Scripts\python -m celery -A config worker -l info --pool=solo
```

```powershell
.venv\Scripts\python -m celery -A config beat -l info
```

`--pool=solo` is for Windows. Run exactly one `beat`.

## 3. First hotel

1. As the platform administrator, open **Hotels** and add the hotel with its first administrator's email.
2. That person gets an invitation by email (needs Brevo, below), sets a password and signs in at `/login` with the
   hotel's short name.
3. They set up: Settings (currency, tax, times, cancellation policy, reminders), room categories, rooms and beds,
   staff, and the Website page.
4. As platform administrator, write your own **Privacy and terms**.

## 4. Outside services

Each is switched on by its settings and left off when they are empty. **None of Brevo, Monime, R2 or Google has been
tried against the real service in this project**; test each with a test account before relying on it.

| Service | Settings | Without it |
|---|---|---|
| Brevo (email) | `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, `BREVO_SENDER_NAME` | no email, so no invitations, codes or resets |
| Brevo (SMS, WhatsApp) | `BREVO_SMS_SENDER`, `BREVO_WHATSAPP_SENDER`, `BREVO_WHATSAPP_TEMPLATE_ID` | email and in-app only |
| Cloudinary (images) | `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` | images are saved on this computer |
| Monime (online payment) | `MONIME_ACCESS_TOKEN`, `MONIME_SPACE_ID`, `MONIME_WEBHOOK_SECRET`; webhook address `<BACKEND_URL>/api/v1/webhooks/monime/` | cash and manually recorded payments only |
| Cloudflare R2 (backups) | `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `BACKUP_ENCRYPTION_KEY` | no off-site backups |
| Google sign-in | `GOOGLE_OAUTH_CLIENT_ID` | the button is hidden |

Backups and restoring them are described in [DEPLOYMENT.md](DEPLOYMENT.md).

## 5. Tests

Backend tests use the PostgreSQL database in `backend\.env` (Django creates a separate `test_hostel_pms` database).
Over a slow connection this takes a long time. To run them on SQLite instead:

```powershell
cd backend
$env:DATABASE_URL = ""; $env:DIRECT_DATABASE_URL = ""; $env:REDIS_URL = ""
.venv\Scripts\python -m pytest apps
```

(Those settings last until you close the terminal.) The test of two people booking the same room at once only runs on
PostgreSQL.

Front end:

```powershell
cd frontend
npm test
npm run build
```

After changing the API, refresh the description the front-end tests check against:

```powershell
npm run schema
```

## 6. API reference

With the API running: `/api/docs/` (browsable) and `/api/schema/` (OpenAPI file).
