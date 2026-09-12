#!/usr/bin/env bash
# Repair a newly imported MKV only when its first SeekHead lacks Cues.
set -euo pipefail

event="${radarr_eventtype:-${sonarr_eventtype:-}}"
file="${radarr_moviefile_path:-${sonarr_episodefile_path:-}}"
fixseek="${CHILL_FIXSEEK:-/usr/local/bin/fixseek.py}"

if [[ "$event" == "Test" ]]; then
  exec "$fixseek" --self-test
fi

[[ -n "$file" ]] || exit 0
case "$file" in
  *.mkv | *.MKV) ;;
  *) exit 0 ;;
esac

printf 'chill-import-remux event=%s file=%s\n' "$event" "$file"
exec ionice -c2 -n7 nice -n10 "$fixseek" --apply "$file"
