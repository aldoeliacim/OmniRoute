# jfa-go + retro-station + voice stack. All from CT102, payloads in /opt.
{ pkgs, ... }:
let
  # ES-DE 3.4.1 as the official upstream AppImage, wrapped in an FHS env.
  # WHY this and not nixpkgs' emulationstation-de: nixpkgs REMOVED that package
  # over freeimage CVEs, and the pinned pre-removal tree (3.2.0) hit an
  # unfixable "Couldn't create SDL window. Invalid window" under cage on the
  # Arc B580. The upstream AppImage bundles its own SDL and renders cleanly at
  # 4K on HDMI-A-3 (verified: full themed UI, GLES2 on the B580). appimageTools
  # gives a normal `es-de` on PATH and lets us drop the pinned nixpkgs-esde
  # flake input entirely — no second nixpkgs tree to carry and debug.
  es-de = pkgs.appimageTools.wrapType2 {
    pname = "es-de";
    version = "3.4.1";
    src = pkgs.fetchurl {
      url = "https://gitlab.com/es-de/emulationstation-de/-/package_files/288156961/download";
      name = "ES-DE_x64.AppImage";
      hash = "sha256-PGGkTXONVRY9qljt5wcgtCWg32JGDATcI908pYZyNYE=";
    };
  };

  # Xenia Canary (Xbox 360) as its native Linux AppImage, same FHS wrap. Puts a
  # stable `xenia_canary` on PATH so ES-DE's xbox360 custom_systems entry calls
  # it by name — no volatile /nix/store path baked into the user's home config.
  xenia-canary = pkgs.appimageTools.wrapType2 {
    pname = "xenia-canary";
    version = "4d8b3d6";
    src = pkgs.fetchurl {
      url = "https://github.com/xenia-canary/xenia-canary/releases/download/4d8b3d6/xenia_canary_linux.AppImage";
      name = "xenia_canary_linux.AppImage";
      hash = "sha256-do38JyjNFkeDxu2p3uv89CdM22ZfacyF7InR5fkgHdw=";
    };
  };
in
{
  # ── controller: Xbox Wireless Adapter dongle (045e:02fe) ────────────────
  # The generic mt76x2u WiFi driver hijacks this dongle by USB class and spawns
  # a junk wlan netdev, so no gamepad ever enumerates. hardware.xone blacklists
  # mt76x2u + xpad, loads the xone GIP dongle driver, and installs the (unfree)
  # extracted Microsoft dongle firmware (allowed by the host unfree predicate in
  # configuration.nix). The box is ethernet-only, so blacklisting mt76x2u costs
  # nothing. Pair the controller with the dongle's sync button afterward.
  hardware.xone.enable = true;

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
    xenia-canary
    retroarch
    dolphin-emu
    pcsx2
    grim
  ];
  systemd = {
    services.retro-station = {
      wantedBy = [ "multi-user.target" ];
      after = [ "systemd-user-sessions.service" ];
      # cage needs seat access; give it explicitly via SupplementaryGroups.
      # PAMName=login was DROPPED on purpose: it grants the full PAM capability
      # set, and bubblewrap (which appimageTools uses to run ES-DE 3.4.1's FHS
      # env) refuses to start with "Unexpected capabilities but not setuid" when
      # it inherits caps without being setuid. The old native 3.2.0 build had no
      # bwrap so PAMName was harmless then; the AppImage wrap makes it fatal.
      # Verified: with PAMName dropped + seat groups + these tools on PATH, cage
      # modesets HDMI-A-3 at 4K and ES-DE renders (NRestarts=0).
      #
      # retro-station.sh calls bare tool names (id, mkdir, chmod, readlink) and
      # cage/es-de; PAMName's login shell used to supply PATH. Provide them
      # explicitly via `path` (prepends to the unit PATH, no conflict with the
      # NixOS-managed default the way `environment.PATH=` would).
      path = with pkgs; [
        coreutils
        cage
        es-de
      ];
      serviceConfig = {
        User = "aldo";
        SupplementaryGroups = [
          "seat"
          "input"
          "video"
          "render"
          "audio"
        ];
        ExecStart = "/usr/local/bin/retro-station.sh";
        Restart = "always";
        RestartSec = 3;
      };
      environment = {
        SEATD_VTBOUND = "0";
        XDG_RUNTIME_DIR = "/run/user/1000";
        SDL_AUDIODRIVER = "pipewire";
        SDL_JOYSTICK_DISABLE_UDEV = "1";
        # No LD_LIBRARY_PATH SDL3 injection: ES-DE 3.4.1 ships its own SDL inside
        # the AppImage's FHS env, so the pinned-SDL3 hack the 3.2.0 build needed
        # is gone. Verified rendering at 4K under cage on the B580 without it.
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
