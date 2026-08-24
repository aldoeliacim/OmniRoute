# jfa-go + retro-station + voice stack. All from CT102, payloads in /opt.
{ config, pkgs, lib, ... }:
{
  # Vendored from nixpkgs f7d573e6ce (last commit before es-de removal over
  # freeimage CVEs). Explicit, auditable acceptance: this box's ES-DE parses
  # OUR OWN rom art, not untrusted internet images — CVE surface accepted.
  # Drop when nixpkgs reinstates es-de against a patched freeimage.
  # The formal consent switch for the vendored freeimage (nix refuses to
  # eval insecure-marked pkgs otherwise). Scoped to exactly this version.
  nixpkgs.config.permittedInsecurePackages = [
    "freeimage-3.18.0-unstable-2024-04-18"
  ];
  nixpkgs.overlays = [ (final: prev: rec {
    freeimage-vendored = final.callPackage ./pkgs/freeimage.nix { };
    es-de = final.callPackage ./pkgs/es-de.nix { freeimage = freeimage-vendored; };
  }) ];
  # ── jfa-go: Arch binary under nix-ld (runs, verified). ──────────────────
  # ponytail: foreign binary; package with buildGoModule when it breaks.
  users.users.jfa-go = { isSystemUser = true; group = "jfa-go"; home = "/var/lib/jfa-go"; };
  users.groups.jfa-go = {};
  systemd.services.jfa-go = {
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" "jellyfin.service" ];
    serviceConfig = {
      User = "jfa-go";
      WorkingDirectory = "/var/lib/jfa-go";
      ExecStart = "/opt/jfa-go/jfa-go --config /etc/jfa-go/config.ini --data /var/lib/jfa-go";
      Restart = "on-failure";
    };
  };

  # ── retro-station: cage + ES-DE on the Arc, NATIVE. ─────────────────────
  # The whole udevd bug class from the LXC era is gone: real udevd runs here.
  # Keep SDL_JOYSTICK_DISABLE_UDEV=1 anyway (proven stable) until pad
  # hotplug is re-verified natively; then drop it.
  services.seatd.enable = true;
  services.pipewire = { enable = true; alsa.enable = true; pulse.enable = true; };
  users.users.aldo.extraGroups = [ "seat" "input" "video" "render" "audio" ];
  environment.systemPackages = with pkgs; [
    cage es-de retroarch dolphin-emu pcsx2 grim
  ];
  systemd.services.retro-station = {
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-user-sessions.service" ];
    serviceConfig = {
      User = "aldo";
      PAMName = "login";
      TTYPath = "/dev/tty2";
      ExecStart = "/usr/local/bin/retro-station.sh";
      Restart = "always";
      RestartSec = 3;
    };
    environment = {
      SEATD_VTBOUND = "0";
      XDG_RUNTIME_DIR = "/run/user/1000";
      SDL_AUDIODRIVER = "pipewire";
      SDL_JOYSTICK_DISABLE_UDEV = "1";
    };
  };
  systemd.services.retro-quit-watch = {
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 /usr/local/bin/retro-quit-watch.py";
      Restart = "on-failure";
    };
  };

  # ── voice/STT stack: venvs rebuilt later; whisper.cpp binary is C++ ─────
  # whisper-arc: the built whisper-server may run under nix-ld; f5/gsv have
  # python venvs w/ Arch glibc = need rebuild. Ship whisper now, defer f5/gsv
  # behind a rebuild oneshot (they are HAL-voice, not user-facing).
  systemd.services.whisper-arc = {
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.whisper-cpp}/bin/whisper-server -m /opt/whisper.cpp/models/ggml-large-v3-turbo-q8_0.bin --host 127.0.0.1 --port 8081";
      Restart = "on-failure";
    };
  };
}
