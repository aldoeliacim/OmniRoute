# retro-station — local couch-gaming entertainment system.
#
# DELIBERATELY ISOLATED from the Chill media stack (Jellyfin / *arr /
# chill.watch web). Different domain, different user, different hardware path:
# this drives the Arc B580 → HDMI-A-3 → Sony BRAVIA as a cage (wlroots kiosk)
# running the ES-DE frontend over emulators (RetroArch, Dolphin, PCSX2, Xenia).
# It used to live in chill-extra.nix only because both were ported from the same
# old CT102 payload tree — that was an accident of history, not a shared domain.
# Launcher scripts remain in /usr/local/bin (retro-station.sh, retro-quit-watch.py).
{ pkgs, lib, ... }:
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

  # RetroArch MUST be built with withCores: the bare `retroarch` attribute in
  # nixpkgs ships ZERO libretro .so files, so ES-DE's RETROARCH find-rule
  # resolved the binary while %CORE_RETROARCH% resolved nothing, and every
  # libretro launch died with "Couldn't launch game, emulator not found" (its
  # corepath rule looks for /run/current-system/sw/lib/retroarch/cores, which
  # simply did not exist).
  #
  # EVERY core is installed, not a hand-picked subset: ES-DE's es_systems.xml
  # offers many alternate cores per system (a per-game setting Aldo has ON via
  # AlternativeEmulatorPerGame), and a missing .so is indistinguishable from a
  # broken install at the couch. 106 cores cost ~1.2 GiB and are all cached
  # upstream. The list is DERIVED from nixpkgs rather than written out, so it
  # can never drift from what libretro actually ships: this is exactly
  # nixpkgs' own `retroarch-full` predicate, re-implemented here only because
  # retroarch-full takes no `settings` and we need the declarative input
  # config below in the same wrapper.
  #
  # `.meta.broken` cores are excluded (they fail to evaluate); 16 cores are
  # unfree-licensed upstream (snes9x*, genesis-plus-gx, picodrive, mame20xx,
  # fbneo, fbalpha2012, fmsx, opera) and are allowlisted BY NAME in
  # configuration.nix's allowUnfreePredicate — no blanket allowUnfree.
  allLibretroCores =
    let
      usable =
        n:
        let
          c = pkgs.libretro.${n} or null;
          ok = builtins.tryEval (
            builtins.isAttrs c
            && (c ? libretroCore)
            && lib.meta.availableOn pkgs.stdenv.hostPlatform c
            && !(c.meta.broken or false)
          );
        in
        ok.success && ok.value;
    in
    map (n: pkgs.libretro.${n}) (lib.filter usable (builtins.attrNames pkgs.libretro));

  # Standardised controller layout, applied via --appendconfig so it is
  # RE-APPLIED ON EVERY LAUNCH. This matters: RetroArch runs with
  # config_save_on_exit=true and rewrites ~/.config/retroarch/retroarch.cfg
  # when it quits, so anything written into that file by hand is one bad exit
  # away from being lost. An appended config is read AFTER the user cfg and
  # wins, making the layout a property of the system generation instead of a
  # mutable dotfile.
  #
  # DELIBERATELY ABSENT: input_playerN_* face-button binds. RetroArch resolves
  # each bind as `explicit bind, else autoconfig bind`
  # (input_driver.c: bind_joykey != NO_BTN ? bind_joykey : autobind_joykey),
  # and retroarch-joypad-autoconfig already ships a correct profile for this
  # exact pad (udev/Microsoft_X-Box_Series_XS_pad.cfg, vid 1118 pid 2834).
  # Hardcoding the buttons here would BREAK every other controller, and would
  # go stale against upstream. Only hotkeys are pinned, because those are not
  # autoconfigured and are what makes a couch console usable without a
  # keyboard.
  #
  # Button numbers are from that udev profile (evdev order, NOT SDL order):
  #   0=A 1=B 2=X 3=Y 4=LB 5=RB 6=Back/View 7=Start/Menu 8=Guide 9=L3 10=R3
  #   LT/RT are AXES (+2/+5), not buttons, so they cannot be hotkey binds.
  retroarchSettings = {
    # Back/View is the hotkey modifier — the RetroPie/Batocera convention, so
    # muscle memory transfers. input_hotkey_block_delay (frames) lets a quick
    # tap still reach the core as Select, so Back keeps working in-game.
    input_enable_hotkey_btn = "6";
    input_hotkey_block_delay = "5";

    # Back + Start = quit back to ES-DE. THE critical one: without it the only
    # way out of a game is a keyboard Escape, and there is no keyboard here.
    input_exit_emulator_btn = "7";
    # Ask twice before quitting: Start is easy to fat-finger mid-game.
    quit_press_twice = "true";

    # Guide opens the RetroArch menu (matches the autoconfig profile's own
    # input_menu_toggle_btn = 8); Back + Y is the fallback for pads whose
    # Guide button is swallowed by the driver.
    input_menu_toggle_btn = "8";

    input_save_state_btn = "0"; # Back + A
    input_load_state_btn = "1"; # Back + B
    input_state_slot_decrease_btn = "4"; # Back + LB
    input_state_slot_increase_btn = "5"; # Back + RB
    input_toggle_fast_forward_btn = "3"; # Back + Y
    input_rewind_btn = "2"; # Back + X
    input_screenshot_btn = "10"; # Back + R3
    input_pause_toggle_btn = "9"; # Back + L3

    # Rewind must be enabled for the bind above to do anything; it costs a
    # ring buffer of RAM, which this box has in abundance.
    rewind_enable = "true";
    fastforward_ratio = "0.000000"; # unlimited: cap comes from the display

    # Save-state hygiene: auto-index means Back+A never silently clobbers the
    # previous save. Auto-save/load stay OFF — resuming into a state the
    # player did not ask for is confusing on a shared living-room console.
    savestate_auto_index = "true";
    savestate_auto_save = "false";
    savestate_auto_load = "false";

    # Xbox sticks drift; the shipped default of 0.0 makes menus scroll on
    # their own. 0.15 is the usual floor for this pad family.
    input_analog_deadzone = "0.150000";

    # udev reads /dev/input/event* directly, which is what the xone dongle
    # presents. NOT sdl2: retro-station.sh sets SDL_JOYSTICK_DISABLE_UDEV=1,
    # so an SDL joypad driver would be hobbled by our own env.
    input_joypad_driver = "udev";
    input_autodetect_enable = "true";
    input_max_users = "4";

    # ES-DE hands RetroArch a single game and expects it to take the screen.
    video_fullscreen = "true";
    pause_nonactive = "false"; # cage focus flaps; do not freeze the game
  };

  retroarch-with-cores = pkgs.retroarch-bare.wrapper {
    cores = allLibretroCores;
    settings = retroarchSettings;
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
    retroarch-with-cores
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
    # NixOS-managed default the way `environment.PATH=` would). xenia-canary is
    # here so ES-DE's built-in %EMULATOR_XENIA% find-rule (which searches the
    # systempath for `xenia_canary`) resolves it — ES-DE does NOT run arbitrary
    # PATH commands, only find-rule/absolute-path emulators, so a bare launcher
    # name in es_systems.xml gives "emulator not found".
    # ES-DE resolves emulators ONLY through find-rules, and its systempath
    # rules search THIS unit's PATH — not the user login PATH. Every emulator
    # ES-DE may launch must therefore be listed here or it reports
    # "emulator not found": pcsx2-qt (PCSX2 rule) and dolphin-emu (DOLPHIN
    # rule) were missing, which is why PS2 and GameCube failed exactly like
    # the libretro systems did. retroarch is the withCores wrapper above, so
    # adding it here also puts its cores dir on /run/current-system/sw.
    path = with pkgs; [
      coreutils
      cage
      es-de
      xenia-canary
      retroarch-with-cores
      pcsx2
      dolphin-emu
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
      # cage starts Xwayland at :0; export it so emulators ES-DE launches (Xenia
      # needs GTK/X, not the bare Wayland socket) inherit a working DISPLAY.
      # Without it Xenia dies "Failed to initialize GTK+".
      DISPLAY = ":0";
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
