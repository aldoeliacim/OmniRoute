{
  description = "huitecoya — EPYC 7513 hypervisor";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # sops-nix intentionally NOT included yet. It was here to feed a Nextcloud
    # admin password — but the audit showed CT100 runs Immich, not Nextcloud,
    # and nothing in this config currently needs a secret. Add it back the day
    # something actually does; an unused input is a dependency you maintain for
    # free and debug for real.
  };

  outputs =
    {
      self,
      nixpkgs,
      disko,
      ...
    }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
    in
    {
      # Checks are explicit dependencies of the system closure below, not
      # merely flake outputs: nixos-rebuild by itself does NOT run flake check.
      # A normal build/switch cannot bypass these gates.
      #
      # Each is a derivation that builds iff the tool exits 0. Deliberately NOT
      # combined into one script: a failure names the tool that failed.
      checks.${system} = {
        chill-automation =
          pkgs.runCommand "check-chill-automation"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.bash
                pkgs.ffmpeg
                pkgs.shellcheck
              ];
            }
            ''
              cp -r ${./chill-automation} automation
              chmod -R u+w automation
              # The flake source contains tracked payloads, including nested ones.
              find automation -type f -name '*.sh' -print0 | xargs -0 -r shellcheck
              shellcheck ${./check-gate-test.sh}
              export PYTHONDONTWRITEBYTECODE=1
              python3 -W error::ResourceWarning -m unittest discover -s automation/contracts -v
              python3 -W error::ResourceWarning -m unittest discover -s automation/gc -v
              python3 -W error::ResourceWarning -m unittest discover -s automation/io -v
              bash automation/monitor/tests/run.sh
              python3 automation/monitor/payloads/chill_latino_gate.py --self-test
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
        modules = [
          { system.extraDependencies = builtins.attrValues self.checks.${system}; }
          disko.nixosModules.disko
          ./disko.nix
          ./configuration.nix
          ./chill.nix
          ./chill-automation/arr
          ./chill-custom.nix
          ./chill-extra.nix
          ./retro-station.nix
          ./ingress.nix
          ./observ.nix
          ./backup.nix
          ./capability-lab.nix
          ./hal-compute.nix
          ./hal-voice.nix
          ./hal-realtime.nix
          ./skullking.nix
          ./chill-stats.nix
          ./quetzalogic-backend.nix
          ./arena101.nix
          ./host-services.nix
          ./gpu-watchdog.nix
          ./services.nix
        ];
      };
    };
}
