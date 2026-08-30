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
    {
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
