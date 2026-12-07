# Deployment guide (Linux server, no Docker)

For Render's free hosting see [RENDER.md](RENDER.md).

**This guide has not been run on a real server.** It is written from the code and settings in this repository. Rehearse
it on a staging machine first, including a restore.

## What runs

| Process | Command (from `backend/`) | Notes |
|---|---|---|
| API and WebSockets | `daphne -b 127.0.0.1 -p 8000 config.asgi:application` | behind nginx |
| Background worker | `celery -A config worker -l info` | email, backups, reconciliation |
| Scheduler | `celery -A config beat -l info` | run exactly one |
| Web app | static files from `frontend/dist/` | served by nginx |

Also needed: PostgreSQL (Neon), Redis, and HTTPS. Without Redis, rate limits and live notifications are per process and
background jobs run inside web requests, so do not go live without it.

**The web app and the API must be on the same site** (one domain, as below). The sign-in cookie is `SameSite=Strict`.

## 1. Server and code

Install Python 3.13, Node.js (current LTS or newer), nginx and Redis. Create an unprivileged user (here `hotel`) and
put the code in `/srv/hotel`.

```bash
cd /srv/hotel/backend
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
cd ../frontend && npm ci && npm run build
```

## 2. Settings

Copy `backend/.env.example` to `backend/.env`, make it readable only by the service user (`chmod 600`), and fill it in.

Required:

- `DEBUG=False`
- `DJANGO_SECRET_KEY`: 50 or more random characters.
  `python -c "import secrets; print(secrets.token_urlsafe(64))"`
- `MFA_ENCRYPTION_KEY`: another random value. Set it **before anyone turns on two-step sign-in**, and never change it.
- `ALLOWED_HOSTS`, `FRONTEND_URL`, `BACKEND_URL`, `CORS_ALLOWED_ORIGINS`: your domain, with `https://` on the URLs.
- `DATABASE_URL` (Neon pooled endpoint) and `DIRECT_DATABASE_URL` (unpooled).
- `REDIS_URL`, `CELERY_TASK_ALWAYS_EAGER=False`
- `AUTH_COOKIE_SECURE=True`
- `CLOUDINARY_*`: without them uploads go to the local disk.
- `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`: without them no email is sent, including invitations and password resets.
- `BREVO_SMS_SENDER`, `BREVO_WHATSAPP_SENDER`, `BREVO_WHATSAPP_TEMPLATE_ID`: optional text and WhatsApp copies of
  notifications. Brevo charges per message. Each hotel also has to switch them on in Settings. WhatsApp needs a number
  connected in Brevo and an approved template with no variables, and SMS must work too (it confirms phone numbers).
  `NOTIFICATION_DAILY_PAID_LIMIT` caps paid messages per person per day.
- `R2_*`, `BACKUP_ENCRYPTION_KEY`: keep a copy of the key **somewhere other than this server**.

`PLATFORM_CONTACT_EMAIL`, `PLATFORM_CONTACT_PHONE`, `PLATFORM_WHATSAPP`, `PLATFORM_PRICING_TEXT` appear on the
platform website at `/`; empty ones are left off.

Optional: `GOOGLE_OAUTH_CLIENT_ID` (add your site as an authorised JavaScript origin), `MONIME_*`,
`REQUIRE_PLATFORM_ADMIN_TWO_STEP=True` (recommended once your platform admins are ready to set it up).

## 3. Database and first account

```bash
cd /srv/hotel/backend
set -a; . ./.env; set +a          # or export DIRECT_DATABASE_URL by hand
DATABASE_URL="$DIRECT_DATABASE_URL" .venv/bin/python manage.py migrate
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py check --deploy
.venv/bin/python manage.py create_platform_admin you@example.com
```

If a value in `.env` contains shell characters, export the variable by hand instead of sourcing the file. Use
`create_platform_admin`; Django's `createsuperuser` does not work with this account model. Sign in at `/login` with the
hotel field empty.

## 4. Services

`/etc/systemd/system/hotel-api.service` (make `hotel-worker` and `hotel-beat` the same way, changing `ExecStart`):

```ini
[Unit]
Description=Hotel API
After=network.target redis-server.service

[Service]
User=hotel
WorkingDirectory=/srv/hotel/backend
ExecStart=/srv/hotel/backend/.venv/bin/daphne -b 127.0.0.1 -p 8000 config.asgi:application
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hotel-api hotel-worker hotel-beat
```

## 5. nginx

Get a certificate (for example with certbot), then:

```nginx
server {
    listen 443 ssl;
    server_name hotels.example.com;
    # ssl_certificate and ssl_certificate_key here
    client_max_body_size 6m;
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy same-origin always;

    root /srv/hotel/frontend/dist;
    location / { try_files $uri /index.html; }
    location /static/ { alias /srv/hotel/backend/staticfiles/; }

    # Public pages come from Django with their content already in the HTML (see "Prerendered public pages").
    location ~ ^/($|privacy$|terms$|hotels/[-a-zA-Z0-9_]+(/(rooms(/[0-9a-f-]+)?|about|gallery|faq|contact|policies/[a-z-]+))?$) {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
    }

    location ~ ^/((api|django-admin|ws|sitemaps)/|robots\.txt$|sitemap\.xml$) {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;   # overwrite: see below
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $http_connection;
        proxy_read_timeout 120s;
    }
}
server {
    listen 80;
    server_name hotels.example.com;
    return 301 https://$host$request_uri;
}
```

`X-Forwarded-For` must be **overwritten**, not appended to. Login lockout and rate limits trust it, so a visitor who
could set it could get round them. If another proxy or CDN sits in front, use nginx's `real_ip` module so
`$remote_addr` is the visitor's address.

If Monime is enabled, register the webhook `https://hotels.example.com/api/v1/webhooks/monime/`.
For refunds and withdrawals, create a separate Monime financial account for each hotel and enter it under
Hotels, Payment account. Never give two hotels the same account. Try a small payment and withdrawal before offering
either to a hotel.

## 6. Backups

The scheduler takes a nightly encrypted backup to R2. After the first night, check its status in the platform backup
screen. To restore into an **empty, migrated** database:

```bash
.venv/bin/python manage.py restore_backup <storage-key> --storage r2 --confirm RESTORE
```

### One hotel's lost records

If records of one hotel have gone missing, preview first. Nothing changes without `--confirm RESTORE`:

```bash
.venv/bin/python manage.py restore_hotel <hotel-slug> <storage-key> --storage r2
```

```bash
.venv/bin/python manage.py restore_hotel <hotel-slug> <storage-key> --storage r2 --confirm RESTORE
```

- It only puts back records that no longer exist. It never overwrites or deletes, so it **cannot undo a wrong edit**.
  Records changed since the backup are counted and left as they are; to recover old values, restore a Neon branch to
  an earlier time and copy them by hand.
- It is all or nothing. If something created since the backup clashes (for example a new room with the same number),
  it stops and names the record.
- It brings back anything missing, **including things removed on purpose** (a deleted staff login, or a guest whose
  data you were asked to erase). Read the preview, and use a backup taken just before the loss.
- Uploaded files are not in backups.

## 7. Check before opening to guests

1. Sign in as the platform administrator, create a test hotel, and accept the emailed invitation.
2. Book a room as a guest; check the verification email arrives.
3. Check a live notification appears without reloading (WebSocket).
4. Take a Monime test payment, if enabled.
5. Restore last night's backup into a spare database.

## Updating

Back up first. Then pull the code, `pip install -r requirements.txt`, `npm ci && npm run build`, `migrate`,
`collectstatic`, and restart the three services.

This release changes how sign-in is kept, so everyone signs in again once after updating.

## Locked out of two-step sign-in

```bash
.venv/bin/python manage.py reset_two_step owner@example.com --hotel hotel-code
```

## Prerendered public pages

The platform home, privacy and terms pages and each hotel's public pages are answered by Django, which puts the
page's title, description, social tags, structured data and a plain copy of its words into the built `index.html`.
The app replaces that copy when it starts.

- Build the front end (`npm run build`) before starting Django, or those addresses answer 503.
- If the build is not at `frontend/dist` beside `backend/`, set `FRONTEND_DIST` to it.
- `FRONTEND_URL` is used for canonical addresses, so it must be your public `https://` address.
- Pages may be cached for five minutes.
- Check with `curl -s https://your-domain/hotels/<slug> | grep og:title`.

## Guest data after a restore

Backups made before a guest's details were removed still contain them. After restoring one, remove those guests
again (the audit log of the running system lists `guest.anonymised`; keep a copy of it before a full restore).

### Getting a hotel's Monime financial account ID

Each hotel needs its own financial account inside your Monime Space (one currency per account). Monime's API gives you the ID:

```powershell
# list the accounts that already exist; each has an "id"
curl https://api.monime.io/v1/financial-accounts -H "Authorization: Bearer $env:MONIME_ACCESS_TOKEN" -H "Monime-Space-Id: $env:MONIME_SPACE_ID"
```

To create one for a new hotel, `POST /v1/financial-accounts` with the same two headers plus an `Idempotency-Key` header (see Monime's "Create Financial Account" API page, docs.monime.io). Copy the returned `id` into Hotels, Payment account in the platform admin. Use the token for the same mode (Test or Live) as the rest of the system.
