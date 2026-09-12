#!/usr/bin/env bash
# All tests run only inside scratch, no real network/sends/production writes.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export PYTHONWARNINGS=error
python3 -m unittest discover -s tests -p test_repairs.py -v
python3 -m unittest discover -s tests -p test_queue.py -v
python3 -m unittest discover -s tests -p test_health.py -v
python3 -m unittest discover -s tests -p test_e2e.py -v
python3 -m unittest discover -s tests -p test_reconciliation.py -v
python3 -m unittest discover -s tests -p test_review.py -v
python3 -m unittest discover -s tests -p test_lifecycle.py -v
python3 -m unittest discover -s tests -p test_reconcile_cost.py -v
python3 -m compileall -q payloads tests
bash -n payloads/chill_health_check.sh payloads/chill_latino_gate_notify.sh
# test_original_regressions.py is a deliberately RED baseline, not this GREEN suite.
