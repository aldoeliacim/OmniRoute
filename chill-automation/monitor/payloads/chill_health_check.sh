#!/usr/bin/env bash
# Native read-only health. Empty stdout + exit 0 = healthy, nonzero = findings/failure.
set -euo pipefail
exec ssh -o ConnectTimeout=10 -o BatchMode=yes huitecoya \
  sudo -n python3 /usr/local/bin/chill_health_probe.py
