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
# The llama-server argv — including the MEASURED `-t 24` optimum for this EPYC
# 7513 and the `--load-mode mlock` of the ~104 GB model — stays in
# /srv/models/serve_qwen.sh so that file remains the single source of truth for
# tuning. This unit only supervises it and grants the memlock budget mlock needs.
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
      # Background fallback lane — must never starve Jellyfin or interactive work.
      Nice = 10;
    };
  };
}
