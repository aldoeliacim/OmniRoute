# retro-station — local couch-gaming entertainment system.
#
# DELIBERATELY ISOLATED from the Chill media stack (Jellyfin / *arr /
# chill.watch web). Different domain, different user, different hardware path:
# this drives the Arc B580 → HDMI-A-3 → Sony BRAVIA as a cage (wlroots kiosk)
# running the ES-DE frontend over emulators (RetroArch, Dolphin, PCSX2, Xenia).
# It used to live in chill-extra.nix only because both were ported from the same
# old CT102 payload tree — that was an accident of history, not a shared domain.
# Launcher scripts remain in /usr/local/bin (retro-station.sh, retro-quit-watch.py).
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

  # ES-DE launch wrapper for Xenia. TWO problems it solves, both verified:
  #  1. ES-DE 3.4.1 can't resolve a bare `xenia-canary` from a <command> (it
  #     needs a find-rule variable or an absolute path) → "emulator not found".
  #  2. Xenia is itself a bwrap-wrapped AppImage launched *inside* ES-DE's own
  #     bwrap sandbox, and ES-DE's child env has NO DISPLAY set — so Xenia dies
  #     with "Failed to initialize GTK+". Xenia needs the Xwayland X socket
  #     (DISPLAY=:0 under cage), not the bare Wayland socket. This wrapper forces
  #     DISPLAY/XDG_RUNTIME_DIR and execs the real binary by absolute path.
  #     Verified: with the wrapper, Xenia boots WALL-E even under `env -i`.
  xenia-launch = pkgs.writeShellScriptBin "xenia-launch" ''
    export DISPLAY="''${DISPLAY:-:0}"
    export XDG_RUNTIME_DIR="''${XDG_RUNTIME_DIR:-/run/user/1000}"
    exec ${xenia-canary}/bin/xenia-canary "$@"
  '';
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

  # ── cage/wayland seat + HDMI audio ──────────────────────────────────────
  # seatd hands cage the DRM master + input seat; pipewire is the single HDMI
  # audio route for ES-DE/RetroArch/cubeb emulators. (The HAL voice stack does
  # file-based ffmpeg, not live playback, so pipewire is purely for gaming.)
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
    xenia-launch
    retroarch
    dolphin-emu
    pcsx2
    grim
  ];

  # ── retro-station: cage + ES-DE on the Arc, NATIVE. ─────────────────────
  # The whole udevd bug class from the LXC era is gone: real udevd runs here.
  # Keep SDL_JOYSTICK_DISABLE_UDEV=1 anyway (proven stable) until pad
  # hotplug is re-verified natively; then drop it.
  systemd.services.retro-station = {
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

  systemd.services.retro-quit-watch = {
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 /usr/local/bin/retro-quit-watch.py";
      Restart = "on-failure";
    };
  };
}
