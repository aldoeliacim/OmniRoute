#!/run/current-system/sw/bin/bash
# Switch production to one rehearsed system, with automatic rollback. Usage (root):
#   switch.sh <tag> <system-path>
# Refuses unless preswitch.sh <tag> completed for exactly <system-path>. Reissues the
# migration receipt from the hash the CURRENT system authorizes to the one the new system
# requires (reissue-receipt.py keeps the old receipt), switches, then judges the outcome by
# the service itself: active, a stable main PID and /api/health 200. Both the
# profile update and switch-to-configuration must also succeed.
# Any failure restores the old receipt and the previous system, and re-verifies health.
set -u
TAG=${1:?tag}; NEW=${2:?system path}
D=/home/hal/omniroute-safety-stop-release-20261101-driver
OUT=/home/hal/.hermes/cache/scratch/switch-$TAG.txt
PRE=/home/hal/.hermes/cache/scratch/preswitch-$TAG.txt
RECEIPT=/etc/omniroute/migration-receipt.json
HEALTH=http://127.0.0.1:20128/api/health
: > "$OUT"; chown hal "$OUT"
log() { echo "$*" | tee -a "$OUT"; }
fail() { log "switch=REFUSED $*"; exit 2; }

grep -qx 'preswitch_complete=1' "$PRE" 2>/dev/null || fail "no completed preswitch for $TAG"
grep -qx 'rehearsal_verdict=pass' "$PRE" || fail "preswitch $TAG has no passing rehearsal verdict"
grep -qx "system=$NEW" "$PRE" || fail "preswitch $TAG rehearsed a different system"
[ -x "$NEW/bin/switch-to-configuration" ] || fail "not a system: $NEW"

PREV=$(readlink -f /run/current-system)
[ "$PREV" != "$NEW" ] || fail "already running $NEW"
required() { grep -o -E 'migration-receipt\.json sha256-[A-Za-z0-9+/=]+' "$1/etc/systemd/system/omniroute.service" | awk '{print $2}' | head -1; }
# The receipt version a system's migrated-state guard accepts (1 = legacy device identity).
receipt_version() {
  local g; g=$(grep -o -E '/nix/store/[a-z0-9]{32}-check-migrated-state\.py' "$1/etc/systemd/system/omniroute.service" | head -1)
  [ -n "$g" ] && grep -q -E '^RECEIPT_VERSION = 2$' "$g" && echo 2 || echo 1
}
OLD_HASH=$(required "$PREV"); NEW_HASH=$(required "$NEW"); NEW_VERSION=$(receipt_version "$NEW")
[ -n "$OLD_HASH" ] && [ -n "$NEW_HASH" ] || fail "cannot read the receipt hash a system requires"
CUR_VERSION=$(python3 -c "import json;print(json.load(open('$RECEIPT')).get('version'))")
log "previous=$PREV"; log "next=$NEW"; log "receipt $OLD_HASH v$CUR_VERSION -> $NEW_HASH v$NEW_VERSION"

healthy() {
  # $1: the system that must be current. The healthy process must have started after $STARTED.
  local pid=0 i
  for i in $(seq 1 60); do
    sleep 2
    [ "$(readlink -f /run/current-system)" = "$1" ] || continue
    [ "$(systemctl is-active omniroute)" = active ] || continue
    local now; now=$(systemctl show omniroute -p MainPID --value)
    [ "$now" != 0 ] || continue
    # A byte-identical unit may be deliberately retained by NixOS. Accept its
    # unchanged process only if both its PID and activation timestamp remain
    # exactly the pre-switch values; changed units still require a fresh start.
    local entered; entered=$(systemctl show omniroute -p ActiveEnterTimestampMonotonic --value)
    if [ "$entered" -le "$STARTED" ]; then
      [ "$UNCHANGED_UNIT" = 1 ] && [ "$now" = "$BEFORE_PID" ] && [ "$entered" = "$STARTED" ] || continue
    fi
    if [ "$now" = "$pid" ] && [ "$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$HEALTH")" = 200 ]; then
      log "healthy system=$1 pid=$now after_s=$((i * 2))"; return 0
    fi
    pid=$now
  done
  return 1
}
STARTED=$(systemctl show omniroute -p ActiveEnterTimestampMonotonic --value)
BEFORE_PID=$(systemctl show omniroute -p MainPID --value)
UNCHANGED_UNIT=0
if cmp -s "$PREV/etc/systemd/system/omniroute.service" "$NEW/etc/systemd/system/omniroute.service"; then
  UNCHANGED_UNIT=1
fi
log "unchanged_omniroute_unit=$UNCHANGED_UNIT before_pid=$BEFORE_PID"

BACKUP=""
if [ "$OLD_HASH" != "$NEW_HASH" ] || [ "$CUR_VERSION" != "$NEW_VERSION" ]; then
  BACKUP=$RECEIPT.pre-$TAG-$(date -u +%Y%m%dT%H%M%SZ)
  /run/current-system/sw/bin/python3 "$D/reissue-receipt.py" "$OLD_HASH" "$NEW_HASH" "$BACKUP" --version "$NEW_VERSION" >> "$OUT" 2>&1 \
    || fail "receipt reissue refused"
  log "receipt_backup=$BACKUP"
fi

switch_rc=0
nix-env --profile /nix/var/nix/profiles/system --set "$NEW" && "$NEW/bin/switch-to-configuration" switch >> "$OUT.log" 2>&1 || switch_rc=$?
log "switch_to_configuration_rc=$switch_rc"
if [ "$switch_rc" -eq 0 ] && healthy "$NEW"; then log "switch=OK"; exit 0; fi

log "switch=FAILED; rolling back"
sudo -n journalctl -u omniroute --since "-3min" --no-pager -o cat | tail -15 >> "$OUT" 2>&1
restore_rc=0
if [ -n "$BACKUP" ]; then
  install -o root -g omniroute -m 0640 "$BACKUP" "$RECEIPT.rollback.tmp" && mv -f "$RECEIPT.rollback.tmp" "$RECEIPT" || restore_rc=$?
  if [ "$restore_rc" -eq 0 ]; then
    log "receipt_restored_from=$BACKUP"
  else
    log "receipt_restore_rc=$restore_rc"
  fi
fi
rollback_profile_rc=0
nix-env --profile /nix/var/nix/profiles/system --set "$PREV" || rollback_profile_rc=$?
log "rollback_profile_rc=$rollback_profile_rc"
rollback_rc=0
"$PREV/bin/switch-to-configuration" switch >> "$OUT.log" 2>&1 || rollback_rc=$?
log "rollback_switch_rc=$rollback_rc"
if healthy "$PREV"; then
  if [ "$restore_rc" -eq 0 ] && [ "$rollback_profile_rc" -eq 0 ] && [ "$rollback_rc" -eq 0 ]; then
    log "rollback=OK"
  else
    log "rollback=FAILED"
  fi
else
  log "rollback=UNHEALTHY"
fi
exit 1
