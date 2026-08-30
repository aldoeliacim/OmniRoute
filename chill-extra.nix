# jfa-go + retro-station + voice stack. All from CT102, payloads in /opt.
{
  pkgs,
  lib,
  nixpkgs-esde,
  ...
}:
let
  # es-de from the pinned pre-removal tree — its own deps, its own consent.
  # (Current nixpkgs removed emulationstation-de outright over freeimage CVEs,
  # so the pin is mandatory, not convenience.)
  pkgs-esde = import nixpkgs-esde {
    system = "x86_64-linux";
    config.allowInsecurePredicate = p: (p.pname or "") == "freeimage";
  };

  # ES-DE fails with "Couldn't create SDL window. Invalid window" under cage,
  # although cage itself modesets HDMI-A-3 at 3840x2160@60 fine.
  # Verified: nixpkgs "SDL2" IS sdl2-compat (SDL2.pname == "sdl2-compat"), a
  # shim that dlopen()s libSDL3 at runtime — so SDL3 never appears in ldd and
  # never lands in es-de's closure. Overriding to the NEWER sdl2-compat
  # (2.32.70) was tried and made it worse: that shim rejects the pinned tree's
  # SDL3 3.4.12 with "Failed loading SDL3 library". So keep the pinned shim
  # and just make SDL3 reachable (see LD_LIBRARY_PATH on the unit below).
  es-de = pkgs-esde.emulationstation-de;
in
{
  # ── jfa-go: Arch binary under nix-ld (runs, verified). ──────────────────
  # ponytail: foreign binary; package with buildGoModule when it breaks.
  users = {
    users.jfa-go = {
      isSystemUser = true;
      group = "jfa-go";
      home = "/var/lib/jfa-go";
    };

    groups.jfa-go = { };
  };
  systemd.services.jfa-go = {
    wantedBy = [ "multi-user.target" ];
    after = [
      "network.target"
      "jellyfin.service"
    ];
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
  services = {
    seatd.enable = true;

    pipewire = {
      enable = true;
      alsa.enable = true;
      pulse.enable = true;
    };
  };
  users.users.aldo.extraGroups = [
    "seat"
    "input"
    "video"
    "render"
    "audio"
  ];
  environment.systemPackages = with pkgs; [
    cage
    es-de
    retroarch
    dolphin-emu
    pcsx2
    grim
  ];
  systemd = {
    services.retro-station = {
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
        # sdl2-compat is a SHIM: its libSDL2.so dlopen()s libSDL3.so at runtime,
        # so SDL3 never lands in es-de's closure and it dies AFTER cage has
        # modeset — reads like a display bug, isn't.
        # Pair by tree: es-de is pinned, links the pinned shim 2.32.52, which
        # wants the pinned SDL3 3.2.10. (Current nixpkgs' shim 2.32.70 refuses
        # 3.2.10 outright — "SDL3 library is too old, need at least 3.2.12" —
        # so the two trees must not be mixed.)
        # With this pairing SDL3 loads cleanly and the remaining failure is the
        # genuine upstream one: "Couldn't create SDL window. Invalid window".
        # ponytail: that window bug is unfixed — es-de 3.2.0 on sdl2-compat
        # under cage. Next lever is a newer ES-DE built from source, not nixpkgs
        # (which dropped the package over freeimage CVEs).
        LD_LIBRARY_PATH = lib.makeLibraryPath [ pkgs-esde.sdl3 ];
      };
    };

    services.retro-quit-watch = {
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        ExecStart = "${pkgs.python3}/bin/python3 /usr/local/bin/retro-quit-watch.py";
        Restart = "on-failure";
      };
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
