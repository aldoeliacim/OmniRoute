{
  description = "huitecoya — EPYC 7513 hypervisor";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    # Hardware-only update: keep every application on the original nixpkgs pin.
    nixpkgs-hardware.url = "github:NixOS/nixpkgs/55bfb4d7437bd4e09ab7cba58a43bd68eb310044";
    nixpkgs-prowlarr.url = "github:NixOS/nixpkgs/4975466d324710c576dc11ad614684e6bd8cad8e";
    omniroute-runtime = {
      url = "path:/cloud/hermes-dev/artifacts/omniroute/3.8.52-custom-c00169897-x86_64-public-manifests-20261029-01";
      flake = false;
    };
    hal-native-runtime.url = "path:/var/lib/hal-native-repaired-20261031";
    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # sops-nix intentionally NOT included yet. It was here to feed a Nextcloud
    # admin password — but the audit showed CT100 runs Immich, not Nextcloud,
    # OmniRoute's runtime credentials are managed separately outside the Nix
    # store; do not embed them in this flake or its inputs.
  };

  outputs =
    {
      self,
      nixpkgs,
      nixpkgs-prowlarr,
      nixpkgs-hardware,
      omniroute-runtime,
      hal-native-runtime,
      disko,
      ...
    }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      hardwarePkgs = nixpkgs-hardware.legacyPackages.${system};
      inherit (nixpkgs) lib;
      importRemux = import ./chill-automation/remux/package.nix { inherit pkgs lib; };
      publicOmniArchive = pkgs.fetchurl {
        url = "https://registry.npmjs.org/omniroute/-/omniroute-3.8.52.tgz";
        hash = "sha256-T7Vw99swmfwcwB0W9ON8DBoctDBJ/z6F+/v6hsZrhqc=";
      };
      omniPackage = pkgs.runCommand "omniroute-custom-3.8.52-x86_64" { } ''
        mkdir -p "$out/nix-runtime-deps"
        for path in ${omniroute-runtime}/*; do ln -s "$path" "$out/$(basename "$path")"; done
        ln -s ${pkgs.libsecret} "$out/nix-runtime-deps/libsecret"
        ln -s ${pkgs.glib} "$out/nix-runtime-deps/glib"
        ln -s ${pkgs.stdenv.cc.cc.lib} "$out/nix-runtime-deps/gcc-lib"
      '';
    in
    {
      # Checks are explicit dependencies of the system closure below, not
      # merely flake outputs: nixos-rebuild by itself does NOT run flake check.
      # A normal build/switch cannot bypass these gates.
      #
      # Each is a derivation that builds iff the tool exits 0. Deliberately NOT
      # combined into one script: a failure names the tool that failed.
      checks.${system} = {
        omniroute-secret-provenance =
          pkgs.runCommand "check-omniroute-secret-provenance"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.gitleaks
              ];
            }
            ''
              export PROVENANCE_GUARD=${./omniroute/verify-secret-provenance.py}
              export GITLEAKS=${pkgs.gitleaks}/bin/gitleaks
              export GOMAXPROCS=4
              python3 ${./omniroute/test-secret-provenance.py} -v
              python3 "$PROVENANCE_GUARD" "$GITLEAKS" ${omniroute-runtime} ${publicOmniArchive}
              touch "$out"
            '';
        omniroute-runtime =
          pkgs.runCommand "check-omniroute-runtime"
            {
              nativeBuildInputs = [
                pkgs.nodejs_24
                pkgs.python3
              ];
            }
            ''
              export RELEASE_AUDIT=${./omniroute/omniroute-release-audit-20261029.py}
              python3 ${./omniroute/omniroute-release-audit-test-20261029.py} -v
              python3 "$RELEASE_AUDIT" ${omniroute-runtime}
              export MANIFEST_GUARD=${./omniroute/public-manifest-policy.py}
              python3 ${./omniroute/test-release-public-manifest.py} -v
              python3 "$MANIFEST_GUARD" validate ${omniroute-runtime}
              cd ${omniPackage}
              node -e 'for (const name of ["keytar", "sharp", "wreq-js", "@ngrok/ngrok", "sqlite-vec", "better-sqlite3"]) require(name)'
              node bin/omniroute.mjs --help > /dev/null
              node bin/omniroute.mjs serve --help > /dev/null
              node ${./omniroute/preflight-test.cjs} ${./omniroute/check-next-action-key.cjs} "$TMPDIR"
              mkdir "$TMPDIR/preview"
              node ${./omniroute/preview-preflight-test.cjs} ${./omniroute/check-next-preview.cjs} "$TMPDIR/preview"
              touch "$out"
            '';
        omniroute-unit = pkgs.runCommand "check-omniroute-unit" { } ''
          unit=${
            self.nixosConfigurations.huitecoya.config.systemd.units."omniroute.service".unit
          }/omniroute.service
          grep -F 'Type=notify' "$unit"
          grep -F 'NotifyAccess=all' "$unit"
          grep -F 'ProtectSystem=strict' "$unit"
          grep -F 'ConditionPathExists=/etc/omniroute/writer-enabled' "$unit"
          grep -F 'EnvironmentFile=/etc/omniroute/environment' "$unit"
          grep -F 'BindPaths=/var/cache/omniroute/route-cache:' "$unit"
          grep -F 'BindReadOnlyPaths=/etc/omniroute/prerender-manifest.json:' "$unit"
          grep -F 'check-next-action-key.cjs' "$unit"
          grep -F 'check-next-preview.cjs' "$unit"
          grep -F 'check-migrated-state.py' "$unit"
          ! grep -F 'NEXT_CACHE_DIR=' "$unit"
          ! grep -F -- '--host' "$unit"
          touch "$out"
        '';
        omniroute-state-relocation =
          pkgs.runCommand "check-omniroute-state-relocation" { nativeBuildInputs = [ pkgs.python3 ]; }
            ''
              export RELOCATE_SCRIPT=${./omniroute/omniroute-state-relocate-20261029.py}
              python3 ${./omniroute/omniroute-state-relocate-test-20261029.py} -v
              touch "$out"
            '';
        omniroute-state-guard =
          pkgs.runCommand "check-omniroute-state-guard" { nativeBuildInputs = [ pkgs.python3 ]; }
            ''
              export STATE_GUARD=${./omniroute/check-migrated-state.py}
              python3 ${./omniroute/state-guard-test.py} -v
              touch "$out"
            '';
        chill-ddns = pkgs.runCommand "check-chill-ddns" { nativeBuildInputs = [ pkgs.python3 ]; } ''
          export PYTHONDONTWRITEBYTECODE=1
          python3 -W error::ResourceWarning -m unittest discover -s ${./ddns} -v
          touch "$out"
        '';
        chill-automation =
          pkgs.runCommand "check-chill-automation"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.bash
                pkgs.ffmpeg
                pkgs.mkvtoolnix-cli
                pkgs.shellcheck
                pkgs.util-linux
              ];
            }
            ''
              cp -r ${./chill-automation} automation
              chmod -R u+w automation
              # The flake source contains tracked payloads, including nested ones.
              find automation -type f -name '*.sh' -print0 | xargs -0 -r shellcheck
              shellcheck ${./check-gate-test.sh} ${./tests/test-gpu-platform.sh}
              export PYTHONDONTWRITEBYTECODE=1
              python3 -W error::ResourceWarning -m unittest discover -s automation/contracts -v
              python3 -W error::ResourceWarning -m unittest discover -s automation/gc -v
              python3 -W error::ResourceWarning -m unittest discover -s automation/io -v
              cp ${./gpu-watchdog.nix} gpu-watchdog.nix
              python3 -W error::ResourceWarning -m unittest discover -s automation/gpu -v
              python3 -W error::ResourceWarning -m unittest discover -s automation/remux -v
              bash automation/monitor/tests/run.sh
              python3 automation/monitor/payloads/chill_latino_gate.py --self-test
              touch "$out"
            '';
        chill-import-remux-runtime =
          pkgs.runCommand "check-chill-import-remux-runtime" { nativeBuildInputs = [ pkgs.ffmpeg ]; }
            ''
              work="$TMPDIR/remux-runtime"
              mkdir -p "$work"
              env -i radarr_eventtype=Test ${importRemux.hook}/bin/chill-import-remux.sh
              ffmpeg -hide_banner -loglevel error \
                -f lavfi -i testsrc=size=160x90:rate=10 \
                -f lavfi -i sine=frequency=440:sample_rate=48000 \
                -t 2 -c:v mpeg4 -c:a aac -f matroska pipe:1 > "$work/bad.mkv"
              env -i \
                radarr_eventtype=Download \
                radarr_moviefile_path="$work/bad.mkv" \
                ${importRemux.hook}/bin/chill-import-remux.sh
              env -i ${importRemux.fixseek}/bin/fixseek.py --check "$work/bad.mkv"
              touch "$out"
            '';
        # Official RFC 166 formatter. --check exits non-zero on drift.
        format = pkgs.runCommand "check-nixfmt" { nativeBuildInputs = [ pkgs.nixfmt ]; } ''
          # A Git flake supplies tracked source only. Recurse into nested modules
          # (including arr) and hidden Nix files; NUL delimiters preserve spaces.
          cd ${./.}
          # --verify checks that formatting preserves meaning; --strict selects
          # stricter line breaking. xargs propagates any formatter failure.
          find . -type f -name '*.nix' -print0 | xargs -0 -r nixfmt --check --strict --verify
          touch $out
        '';

        # Anti-patterns. statix.toml disables repeated_keys on purpose - see
        # the reasoning in that file before re-enabling it.
        statix = pkgs.runCommand "check-statix" { nativeBuildInputs = [ pkgs.statix ]; } ''
          # cd into the tree, do NOT pass it as an argument: statix finds
          # statix.toml by walking up from CWD, not from the target path, so
          # `statix check ${./.}` silently ignores the config and fires rules
          # we disabled on purpose.
          cd ${./.}
          statix check
          touch $out
        '';

        # Unused bindings. --fail turns findings into a non-zero exit.
        deadnix = pkgs.runCommand "check-deadnix" { nativeBuildInputs = [ pkgs.deadnix ]; } ''
          # --hidden also scans .*.nix; without it a stray hidden file
          # silently skips the gate.
          deadnix --fail --hidden ${./.}
          touch $out
        '';
      };

      # No arguments: format tracked Nix files recursively, not untracked backups.
      # Explicit arguments are forwarded to the same pinned formatter.
      formatter.${system} = pkgs.writeShellApplication {
        name = "format-tracked-nix";
        runtimeInputs = [
          pkgs.git
          pkgs.findutils
          pkgs.nixfmt
        ];
        text = ''
          if (( $# > 0 )); then
            exec nixfmt --strict --verify "$@"
          fi
          cd "$(git rev-parse --show-toplevel)"
          git ls-files -z -- '*.nix' | xargs -0 -r nixfmt --strict --verify
        '';
      };

      nixosConfigurations.huitecoya = nixpkgs.lib.nixosSystem {
        system = "x86_64-linux";
        specialArgs = {
          inherit hardwarePkgs;
          halNativeRuntime = hal-native-runtime.packages.${system}.native-runtime;
        };
        modules = [
          { system.extraDependencies = builtins.attrValues self.checks.${system}; }
          disko.nixosModules.disko
          ./disko.nix
          ./codex.nix
          ./configuration.nix
          ./hal-user.nix
          ./hal-hermes-native.nix
          { services.halHermesNative.enable = true; }
          ./hardware-platform.nix
          ./chill.nix
          { services.prowlarr.package = nixpkgs-prowlarr.legacyPackages.${system}.prowlarr; }
          ./chill-automation/arr
          ./chill-custom.nix
          ./chill-extra.nix
          ./retro-station.nix
          ./ingress.nix
          ./observ.nix
          ./backup.nix
          ./capability-lab.nix
          ./hal-compute.nix
          ./leadops-crawler.nix
          ./hal-voice.nix
          ./hal-realtime.nix
          ./skullking.nix
          ./chill-stats.nix
          ./quetzalogic-backend.nix
          ./arena101.nix
          ./arena101-runner.nix
          ./quetzalogic-runners.nix
          ./host-services.nix
          ./gpu-watchdog.nix
          ./services.nix
          ./omniroute/omniroute.nix
          {
            services.omniroute = {
              enable = true;
              package = omniPackage;
              releaseNarHash =
                (builtins.fromJSON (builtins.readFile ./flake.lock)).nodes.omniroute-runtime.locked.narHash;
            };
          }
        ];
      };
    };
}
