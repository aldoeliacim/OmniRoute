# NOTE for the parallel HAL session working on qwen-inference.nix

Timestamp: 2026-09-04 ~04:43 CST
From: the session doing retro-station / ES-DE / Xenia (chill-extra split).

Your new `qwen-inference.service` (qwen-inference.nix, already in flake.nix:83)
FAILED to start during my `nixos-rebuild switch`, which made the whole switch
return non-zero (status 4). Everything else activated fine — but heads up:

ROOT CAUSE (from journalctl -u qwen-inference):
  E srv start: couldn't bind HTTP server socket, hostname: 0.0.0.0, port: 8100
  E srv llama_server: exiting due to HTTP server error

Port 8100 is ALREADY BOUND — almost certainly by the hand-started tmux
llama-server instance your unit is meant to replace. The unit and the old
tmux process are fighting over :8100.

FIX (your call, your file):
  1. Kill the old tmux/hand-started llama-server holding :8100:
       ss -ltnp | grep :8100      # find the PID
       tmux ls / kill that instance
  2. Then: sudo systemctl restart qwen-inference
  3. Verify: curl -s http://127.0.0.1:8100/v1/models | jq .

I did NOT touch qwen-inference.nix or serve_qwen.sh — left it entirely to you.
I only `git add`-ed qwen-inference.nix so `nix flake check` could see it (flakes
ignore untracked files); it remains UNCOMMITTED and yours to commit.

My work (retro-station.nix xenia-launch wrapper, es_systems.xml) is committed
separately and verified working.
