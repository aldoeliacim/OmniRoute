{
  description = "huitecoya — EPYC 7513 hypervisor";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Pinned pre-removal nixpkgs tree for es-de + freeimage. Vendoring only
    # the two .nix recipes failed: they need their CONTEMPORARY deps
    # (libtiff.dev_private private headers, OpenEXR2 half.h layout) which
    # current nixpkgs no longer provides. Pull the whole pinned tree instead;
    # the closure is isolated to the es-de package, nothing else uses it.
    nixpkgs-esde.url = "github:NixOS/nixpkgs/f7d573e6ce44e78ce164777b4328427e3577588c";
    # sops-nix intentionally NOT included yet. It was here to feed a Nextcloud
    # admin password — but the audit showed CT100 runs Immich, not Nextcloud,
    # and nothing in this config currently needs a secret. Add it back the day
    # something actually does; an unused input is a dependency you maintain for
    # free and debug for real.
  };

  outputs =
    {
      nixpkgs,
      disko,
      nixpkgs-esde,
      ...
    }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
    in
    {
      # `nixos-rebuild` runs `nix flake check` implicitly, so these gate every
      # rebuild - no CI, no git hook, nothing to remember or install. A check
      # that only runs when someone thinks to run it is not a gate.
      #
      # Each is a derivation that builds iff the tool exits 0. Deliberately NOT
      # combined into one script: a failure names the tool that failed.
      checks.${system} = {
        # Official RFC 166 formatter. --check exits non-zero on drift.
        format = pkgs.runCommand "check-nixfmt" { nativeBuildInputs = [ pkgs.nixfmt ]; } ''
          # cd first, then let the SHELL expand the glob. Writing
          # `nixfmt --check ${./.}/*.nix` passes the asterisk through as a
          # literal path (Nix interpolates, the shell never globs), so nixfmt
          # checks nothing and exits 0 - the check passes for ANY input.
          cd ${./.}
          # --strict: stricter line-breaking mode.
          # --verify: nixfmt sanity-checks its own output, so a formatter bug
          #           that changed meaning fails here instead of silently
          #           landing in the config.
          nixfmt --check --strict --verify *.nix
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

      # `nix fmt` formats the whole repo with the official formatter.
      formatter.${system} = pkgs.nixfmt;

      nixosConfigurations.huitecoya = nixpkgs.lib.nixosSystem {
        system = "x86_64-linux";
        specialArgs = { inherit nixpkgs-esde; };
        modules = [
          disko.nixosModules.disko
          ./disko.nix
          ./configuration.nix
          ./chill.nix
          ./chill-custom.nix
          ./chill-extra.nix
          ./ingress.nix
          ./observ.nix
          ./hal-compute.nix
          ./hal-voice.nix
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
