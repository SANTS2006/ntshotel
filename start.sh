#!/usr/bin/env bash
# One process: HTTP and WebSockets. Keep it to one while scheduled jobs run inside it.
set -euo pipefail
cd backend
exec daphne -b 0.0.0.0 -p "${PORT:-10000}" config.asgi:application
