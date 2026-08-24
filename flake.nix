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

  outputs = { self, nixpkgs, disko, ... }: {
    nixosConfigurations.huitecoya = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";
      modules = [
        disko.nixosModules.disko
        ./disko.nix
        ./configuration.nix
            ./chill.nix
            ./chill-custom.nix
            ./chill-extra.nix
            ./ingress.nix
        ./services.nix
      ];
    };
  };
}
