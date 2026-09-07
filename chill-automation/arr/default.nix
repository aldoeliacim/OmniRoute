# Import this directory from the existing, locked NixOS configuration.
{ pkgs, ... }:
let
  patched = import ./packages.nix { inherit pkgs; };
in
{
  services.sonarr.package = patched.sonarr;
  services.radarr.package = patched.radarr;
}
