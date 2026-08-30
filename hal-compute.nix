# hal-compute (was CT105) — HAL TV brain + its own whisper (small model, low
# latency for the living-room assistant button) + Firecrawl scraping stack.
#
# whisper-tv vs whisper-arc: DELIBERATELY separate. whisper-arc (chill-extra.nix)
# serves Chill/voice-clone work on the LARGE model, tuned for accuracy. This
# one serves the TV assistant button on the SMALL model, tuned for latency —
# same port (8081) in the old topology because they lived on different boxes;
# here that collides, so this one moves to 8082.
{ pkgs, ... }:
{
  # The TV reaches the brain over the LAN. Without this the firewall drops
  # every connection from 192.168.1.55 and the app hangs on THINKING with
  # "failed to connect to /192.168.1.1 (port 8099) after 8000ms" -- the eye
  # goes yellow and nothing else ever happens, because that is exactly where
  # HalTurn.post() blocks. The polls fail the same way, silently.
  networking.firewall.allowedTCPPorts = [ 8099 ];

  # -- hal-tv: stdlib-only python, no venv needed --------------------------
  systemd.services.hal-tv = {
    description = "HAL TV brain — assistant-button endpoint for the living-room BRAVIA";
    wantedBy = [ "multi-user.target" ];
    after = [
      "network-online.target"
      "whisper-tv.service"
    ];
    wants = [
      "network-online.target"
      "whisper-tv.service"
    ];
    environment.HAL_TV_WHISPER = "http://127.0.0.1:8082/inference";
    # HERMES_HOST default is the alias aldo@quetzalogic: root cannot resolve it
    # (no ~/.ssh/config for root) AND the gateway user is hal, not aldo -- a
    # wrong username makes every agent turn fail instantly and silently fall
    # back to the slow path. Pin user + tailnet IP.
    environment.HAL_TV_HERMES_HOST = "hal@100.64.0.0";
    # TTS services (f5-arc/gsv-arc) now run on THIS host; brain default still
    # points at 100.64.1.3 (dead dionysus). Point at localhost.
    environment.HAL_TV_TTS_ES = "http://127.0.0.1:8124/tts";
    environment.HAL_TV_TTS_EN = "http://127.0.0.1:9880/tts";
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 /opt/hal_tv_brain.py";
      Restart = "always";
      RestartSec = 5;
    };
    path = [
      pkgs.ffmpeg
      pkgs.curl
      pkgs.openssh
      pkgs.bash
    ]; # brain.py shells out: curl->whisper/agent, ssh->gateway/TTS, ffmpeg->audio, bash
  };

  systemd.services.whisper-tv = {
    description = "whisper.cpp STT server (living-room TV assistant, small/fast model)";
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.whisper-cpp}/bin/whisper-server --model /opt/whisper-tv/models/ggml-small.bin --host 127.0.0.1 --port 8082 --threads 32 --beam-size 1 --best-of 1 --convert --no-timestamps";
      Restart = "always";
      RestartSec = 5;
      Nice = 5;
    };
  };

  # ── firecrawl: docker-compose, run as-is (isolation is the point — many
  # small services with their own DBs; native-izing 5 apps buys nothing) ──
  virtualisation.docker.enable = true;
  systemd.services.firecrawl-compose = {
    description = "Firecrawl stack via docker compose";
    wantedBy = [ "multi-user.target" ];
    after = [
      "docker.service"
      "network-online.target"
    ];
    requires = [ "docker.service" ];
    serviceConfig = {
      WorkingDirectory = "/opt/firecrawl";
      ExecStart = "${pkgs.docker}/bin/docker compose up";
      ExecStop = "${pkgs.docker}/bin/docker compose down";
      Restart = "on-failure";
      RestartSec = 10;
    };
  };
}
