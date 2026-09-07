#!/usr/bin/env bash
# Sender owns delivery; cron MUST be local/log-only, never auto-deliver stdout.
set -euo pipefail
exec python3 "$(dirname -- "${BASH_SOURCE[0]}")/chill_latino_gate_notify.py" "$@"
