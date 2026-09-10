# qwen-inference — Qwen3.8-Flash-Next served by llama.cpp on port 8100,
# OpenAI-compatible. Consumed by:
#   * the quetzalogic gateway (LOCAL_INFERENCE_BASE_URL) as its `local` provider
#   * hermes-agent's register_audit leak judge, as its 3rd fallback lane
#
# WHY A UNIT NOW: this was started by hand in tmux and silently died on every
# reboot / nixos-rebuild (it vanished in the 2026-09-04 switch, leaving the
# gateway advertising a model whose upstream refused every connection). A
# hand-started process is not a service; this makes it survive both.
#
# The llama-server argv — including the MEASURED thread split (`-t 24` for
# latency-bound decode, `-tb 48` for compute-bound prefill; the sweep tables
# live in that file) and the `--load-mode mlock` of the ~104 GB model — stays
# in /srv/models/serve_qwen.sh so that file remains the single source of truth
# for tuning. This unit only supervises it and grants the memlock budget mlock
# needs.
{ pkgs, ... }: {
  systemd.services.qwen-inference = {
    description = "Qwen3.8-Flash-Next (llama.cpp, OpenAI API :8100) — local inference + leak-judge lane";
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.bash}/bin/bash /srv/models/serve_qwen.sh";
      User = "aldo";
      Group = "users";
      Restart = "always";
      RestartSec = 10;
      # --load-mode mlock pins the ~104 GB model resident; the default 8 MB
      # RLIMIT_MEMLOCK makes mlock() fail with EPERM. Raise it for the service.
      LimitMEMLOCK = "infinity";
      # Scheduling. Nice only orders threads INSIDE one cgroup; across cgroups
      # (this unit vs the Incus runner containers vs jellyfin) cgroup-v2
      # cpu.weight decides. Measured 2026-09-05: a DDS pytest matrix in the
      # gh-runner container (cpu.weight 100, uncapped) drove load to 45 and
      # this service's cpu.pressure to full avg60=2.62 while Nice=10 did
      # nothing — every request queued past the gateway's 300 s cap.
      # Weight 300 vs the containers' ~92 gives inference ~3x the share under
      # contention and costs nothing when the box is idle. The containers are
      # additionally hard-capped via Incus limits.cpu.allowance (24 / 8 cores).
      # Keep Nice=10 so it still yields to interactive shells in its own slice.
      Nice = 10;
      CPUWeight = 300;
    };
  };
}
