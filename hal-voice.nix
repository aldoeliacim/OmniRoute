# f5-arc + gsv-arc + whisper-arc — HAL's Arc-GPU voice/STT stack. Native venvs,
# not nix-ld. whisper-arc (STT) was moved here from chill-extra.nix: it is a
# HAL-voice service, not part of the Chill media stack, and belongs with its
# f5/gsv siblings.
#
# WHY NOT nixpkgs.python3Packages.torch: nixpkgs' torch has no Intel XPU
# build variant (CUDA/ROCm/CPU only). PyTorch itself ships XPU wheels only
# via its own index (download.pytorch.org/whl/xpu) — pip is the only real
# distribution channel for this, upstream, not a shortcut I invented.
#
# Requirements files (f5/gsv-requirements.txt) are the EXACT freeze of the
# CT102 venvs (site-packages dist-info, 164/211 pkgs) — same torch==2.13.0+xpu
# both services were proven to run on before tonight, not a guessed version.
{ pkgs, lib, ... }:
let
  # pkgs.python3 floats to whatever this nixpkgs tree's default is (3.14
  # here) — the XPU wheels are cp312-only and the original venvs were 3.12.
  # Pin explicitly; a floating default silently breaks this the next time
  # nixpkgs bumps its python3 alias.
  py = pkgs.python312;
in
{
  users = {
    users.hal-voice = {
      isSystemUser = true;
      group = "hal-voice";
      home = "/var/lib/hal-voice";
    };

    groups.hal-voice = { };
  };
  systemd.tmpfiles.rules = [
    "d /var/lib/hal-voice 0750 hal-voice hal-voice -"
    "d /var/lib/hal-voice/numba-cache 0750 hal-voice hal-voice -"
    "d /var/lib/hal-voice/.cache 0750 hal-voice hal-voice -"
    "d /var/lib/hal-voice/.config 0750 hal-voice hal-voice -"
  ];

  # Provision each venv once, idempotently: skip if the marker file (written
  # only on a clean pip install) already exists, so a switch doesn't re-pull
  # ~10GB of wheels every activation.
  systemd.services.hal-voice-venvs-provision = {
    description = "Provision f5-arc/gsv-arc python venvs (one-time, idempotent)";
    wantedBy = [ "multi-user.target" ];
    before = [
      "f5-arc.service"
      "gsv-arc.service"
    ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      User = "root";
    };
    path = [
      py
      pkgs.gcc
      pkgs.gnumake
      pkgs.pkg-config
    ];
    # libstdc++.so.6 for C-extension builds (pyopenjtalk etc.) that spawn
    # subprocesses expecting a normal FHS runtime linker path.
    environment.LD_LIBRARY_PATH = lib.makeLibraryPath [ pkgs.stdenv.cc.cc.lib ];
    script = ''
            set -eu
            for name in f5:hal-tts gsv:GPT-SoVITS; do
              tag=''${name%%:*}; dir=''${name##*:}
              target=/opt/$dir/venv
              marker=$target/.nix-provisioned
              if [ -f "$marker" ]; then continue; fi
              echo "provisioning $tag venv at $target"
              rm -rf "$target"  # wipe any partial venv from a prior failed attempt
              ${py}/bin/python3 -m venv "$target"
              "$target/bin/pip" install --upgrade pip --quiet
              # numpy has no wheel on the pytorch xpu index and pip's resolver can
              # pick the sdist there instead of PyPI's real wheel (NixOS has no
              # C toolchain by default -> sdist build fails). Install it FIRST
              # from plain PyPI so the xpu-index pass never touches it.
              "$target/bin/pip" install "$(grep '^numpy==' /etc/hal-voice/$tag-requirements.txt)" --quiet
              "$target/bin/pip" install \
                --index-url https://download.pytorch.org/whl/xpu \
                --extra-index-url https://pypi.org/simple \
                -r /etc/hal-voice/$tag-requirements.txt --quiet
              # GPT-SoVITS' English G2P needs NLTK corpora at runtime; without them
              # /tts 500s at the POS-tagger step. Seed once, here, so a venv rebuild
              # can't silently reintroduce it.
              if [ "$tag" = gsv ]; then
                NLTK_DATA=/var/lib/hal-voice/nltk_data "$target/bin/python3" - <<'NLTK'
      import nltk
      for pkg in ("averaged_perceptron_tagger_eng", "averaged_perceptron_tagger",
                  "cmudict", "punkt", "punkt_tab"):
          nltk.download(pkg, download_dir="/var/lib/hal-voice/nltk_data", quiet=True)
      NLTK
              fi
              touch "$marker"
            done
    '';
  };

  environment = {
    etc."hal-voice/f5-requirements.txt".source = ./f5-requirements.txt;

    etc."hal-voice/gsv-requirements.txt".source = ./gsv-requirements.txt;
  };

  systemd.services.f5-arc = {
    description = "F5-Spanish HAL voice (warm) on Arc B580 XPU";
    after = [
      "network.target"
      "hal-voice-venvs-provision.service"
    ];
    requires = [ "hal-voice-venvs-provision.service" ];
    wantedBy = [ "multi-user.target" ];
    # torch's XPU wheel bundles its OWN SYCL/level-zero runtime inside the
    # venv (lib/libsycl.so.9 etc.) — raw ExecStart bypasses venv activation,
    # so that path is never on the loader search path without this.
    environment.LD_LIBRARY_PATH =
      "/run/opengl-driver/lib:"
      + lib.makeLibraryPath [
        pkgs.stdenv.cc.cc.lib
        pkgs.zlib
        pkgs.ffmpeg.lib
      ]
      + ":/opt/hal-tts/venv/lib";
    environment.NUMBA_CACHE_DIR = "/var/lib/hal-voice/numba-cache";
    path = [ pkgs.ffmpeg ]; # pydub shells out to it for audio decode/encode
    serviceConfig = {
      WorkingDirectory = "/opt/hal-tts";
      ExecStart = "/opt/hal-tts/venv/bin/python /opt/hal-tts/f5_service.py";
      Restart = "always";
      RestartSec = 10;
      TimeoutStartSec = 300; # model load ~60s, same as the old unit
      User = "hal-voice";
      SupplementaryGroups = [
        "video"
        "render"
      ]; # Arc GPU access
    };
  };

  systemd.services.gsv-arc = {
    # NOTE: runs on CPU, not the Arc, despite the name. Measured 2026-08-24:
    # oneDNN raises "could not create a primitive" for this model's ops on
    # XPU even with the SDPA/FFT shims that fixed f5-arc. CPU synthesis is
    # ~5.6s, and English is rare in the real TV log, so this is an acceptable
    # ceiling. Device is set in GPT_SoVITS/configs/tts_infer.yaml (device: cpu;
    # the xpu version is saved alongside as tts_infer.yaml.xpu-bak).
    # ponytail: flip back to xpu and retest when Intel fixes oneDNN on Arc.
    description = "GPT-SoVITS HAL English voice (warm) — CPU (see note)";
    after = [
      "network.target"
      "hal-voice-venvs-provision.service"
    ];
    requires = [ "hal-voice-venvs-provision.service" ];
    wantedBy = [ "multi-user.target" ];
    environment.LD_LIBRARY_PATH =
      "/run/opengl-driver/lib:"
      + lib.makeLibraryPath [
        pkgs.stdenv.cc.cc.lib
        pkgs.zlib
        pkgs.ffmpeg.lib
      ]
      + ":/opt/GPT-SoVITS/venv/lib";
    environment.NUMBA_CACHE_DIR = "/var/lib/hal-voice/numba-cache";
    # English G2P needs NLTK corpora; without NLTK_DATA it looks in $HOME and
    # 500s at the tagger step with "Resource averaged_perceptron_tagger_eng
    # not found". Seeded by the provisioning service below.
    environment.NLTK_DATA = "/var/lib/hal-voice/nltk_data";
    serviceConfig = {
      WorkingDirectory = "/opt/GPT-SoVITS";
      ExecStart = "/opt/GPT-SoVITS/venv/bin/python api_v2.py -a 0.0.0.0 -p 9880 -c GPT_SoVITS/configs/tts_infer.yaml";
      Restart = "always";
      RestartSec = 10;
      TimeoutStartSec = 300;
      User = "hal-voice";
      SupplementaryGroups = [
        "video"
        "render"
      ];
    };
  };

  # ── whisper-arc: STT server (whisper.cpp). Moved here from chill-extra.nix ─
  # A C++ binary (may run under nix-ld), unlike f5/gsv which are python venvs.
  # Not GPU-gated the way f5-arc is — it just serves the large-v3-turbo model on
  # 127.0.0.1:8081. This is HAL-voice infrastructure, deliberately NOT Chill.
  systemd.services.whisper-arc = {
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = "${pkgs.whisper-cpp}/bin/whisper-server -m /opt/whisper.cpp/models/ggml-large-v3-turbo-q8_0.bin --host 127.0.0.1 --port 8081";
      Restart = "on-failure";
    };
  };
}
