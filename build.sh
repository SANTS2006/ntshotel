#!/usr/bin/env bash
# Render build: install, build the website, collect static files, update the database.
set -euo pipefail
pip install -r backend/requirements.txt
(cd frontend && npm ci --include=dev && npm run build)
cd backend
python manage.py collectstatic --noinput
# migrations use the unpooled address when there is one (the free plan has no separate release step)
DATABASE_URL="${DIRECT_DATABASE_URL:-$DATABASE_URL}" python manage.py migrate --noinput
