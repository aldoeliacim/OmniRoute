#!/usr/bin/env bash
# END-TO-END proof of the declarative hotkeys, on the REAL display.
#
# The earlier headless attempt was abandoned: video_driver="null" crashes this
# RetroArch build a second into the game loop, so it could never reach the
# point where a hotkey is polled. This runs on the actual production path
# instead -- Xwayland inside the live cage session on the BRAVIA, exactly how
# ES-DE launches it -- and asks the only question that matters:
#
#   does pressing Back+Start on a controller quit the emulator, by itself?
#
# A clean self-exit is the evidence. "The config file was parsed" is not.
set -u
CORE=/run/current-system/sw/lib/retroarch/cores/mesen_libretro.so
ROM=$(find ~/ROMs/nes -maxdepth 1 -name "*.nes" | sort | head -1)
LOG=/tmp/ra-e2e.log

export DISPLAY=:0
export XDG_RUNTIME_DIR=/run/user/1000
export SDL_AUDIODRIVER=pipewire

# Isolated config: never touch Aldo's real retroarch.cfg (RetroArch rewrites
# it on exit, and this test intentionally causes an exit).
D=$(mktemp -d)
cp ~/.config/retroarch/retroarch.cfg "$D/retroarch.cfg"

DECL=$(strings /run/current-system/sw/bin/retroarch \
  | grep -o '/nix/store/[a-z0-9]*-declarative-retroarch.cfg' | head -1)
echo "DECL=$DECL"

timeout 60 retroarch --verbose \
  --config "$D/retroarch.cfg" \
  --appendconfig "$DECL" \
  -L "$CORE" "$ROM" > "$LOG" 2>&1 &
RA=$!
echo "RA_PID=$RA"
sleep 8

if ! kill -0 $RA 2>/dev/null; then
  echo "RESULT=FAIL_EARLY_EXIT"
  grep -viE 'gamemode|libretro INFO' "$LOG" | tail -8
  rm -rf "$D"; exit 1
fi
echo "RA_ALIVE_BEFORE_HOTKEY=yes"

# Prove the declarative values actually reached the running settings struct,
# not merely that the file was read.
grep -E 'Rewind\] Initializing|Found joypad driver|Appending config' "$LOG" | sed 's/^/  evidence: /'

# Virtual Xbox pad: Back (held past the 5-frame hotkey block delay) + Start,
# sent twice because quit_press_twice="true".
sudo timeout 25 python3 /etc/nixos/tests/virtual-xbox-pad.py 3 2>&1 | sed 's/^/  vpad: /'

for _ in $(seq 1 12); do
  kill -0 $RA 2>/dev/null || break
  sleep 1
done

if kill -0 $RA 2>/dev/null; then
  echo "RESULT=FAIL_STILL_RUNNING -- hotkey did NOT fire"
  kill -9 $RA 2>/dev/null
  rm -rf "$D"; exit 1
fi

wait $RA 2>/dev/null; RC=$?
echo "RESULT=PASS_SELF_EXITED rc=$RC"
grep -iE 'Quit|Exiting|Unloading game' "$LOG" | tail -4 | sed 's/^/  /'
rm -rf "$D"
