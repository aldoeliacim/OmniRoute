#!/run/current-system/sw/bin/bash
# Start promote.sh as a systemd transient unit, so the promotion does not depend on the
# session that started it (session cleanup killed two promotions run as session children).
# CPU and I/O priority are unit properties: lowest CPU priority, lowest best-effort I/O
# (the idle I/O class starved `npm pack` behind the Actions runners for 11+ minutes).
# Usage: CAND=… LANE=… NC=… NBASE=… TWIN=… DEPS=… NIXMSG=… [ATT=…] promote-unit.sh [--wait]
# Follow: journalctl -u omniroute-promote-<lane>; log: <release root>/promote-<lane>.log
# Fail before fetching refs or starting a unit; see the stop in promote.sh.
printf '%s\n' 'UNQUALIFIED_PROMOTION_DRIVER: promotion disabled; see promotion qualification evidence' >&2
exit 1

set -euo pipefail
D=$(dirname "$(readlink -f "$0")")
: "${CAND:?}" "${LANE:?}" "${NC:?}" "${NBASE:?}" "${TWIN:?}" "${DEPS:?}" "${NIXMSG:?}"
ATT=${ATT:-01}
REPO=/home/hal/projects/OmniRoute
# the twin ref promote.sh checks, fetched with the caller's credentials
git -C "$REPO" fetch -q fork "+refs/heads/$TWIN:refs/remotes/fork/$TWIN"
LOG=/home/hal/omniroute-live-release-20261102/promote-$LANE.log
args=(--unit="omniroute-promote-$LANE" --uid=hal --gid=hal --collect --working-directory=/home/hal
  -p Nice=19 -p IOSchedulingClass=best-effort -p IOSchedulingPriority=7
  -p "StandardOutput=append:$LOG" -p "StandardError=append:$LOG"
  --setenv=HOME=/home/hal --setenv=PATH=/run/wrappers/bin:/run/current-system/sw/bin
  --setenv=TMPDIR=/home/hal/.hermes/cache/scratch
  --setenv="CAND=$CAND" --setenv="LANE=$LANE" --setenv="NC=$NC" --setenv="NBASE=$NBASE"
  --setenv="TWIN=$TWIN" --setenv="DEPS=$DEPS" --setenv="NIXMSG=$NIXMSG" --setenv="ATT=$ATT")
[ "${1:-}" = --wait ] && args+=(--wait)
echo "log: $LOG"
exec sudo -n systemd-run "${args[@]}" /run/current-system/sw/bin/bash "$D/promote.sh"
