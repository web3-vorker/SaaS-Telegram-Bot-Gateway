#!/usr/bin/env bash
set -euo pipefail

# Запуск TG Bot Gateway
# По умолчанию стартует polling-режим.
# Если нужно webhook-режим, установите MODE=webhook.

cd "$(dirname "$0")"

if [ -f .venv/bin/activate ]; then
  # shellcheck source=/dev/null
  source .venv/bin/activate
fi

export PYTHONPATH="$PWD"

MODE=${MODE:-webhook}
WEBHOOK_HOST=${WEBHOOK_HOST:-0.0.0.0}
WEBHOOK_PORT=${WEBHOOK_PORT:-8001}

if [ "$MODE" = "webhook" ]; then
  exec uvicorn bot.webhook:app --host "$WEBHOOK_HOST" --port "$WEBHOOK_PORT"
else
  exec python -m bot.gateway
fi
