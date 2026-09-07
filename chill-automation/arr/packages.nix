# Native nixpkgs packages already use buildDotnetModule, fixed NuGet/Yarn inputs,
# .NET 8, full UI/runtime packaging, and their upstream package test gates.
# Rebuild the full app rather than transplanting an ABI-sensitive assembly.
{ pkgs }:
let
  patchPackage =
    package: expectedVersion: patch:
    assert package.version == expectedVersion;
    package.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [ patch ];
    });
in
{
  sonarr = patchPackage pkgs.sonarr "4.0.19.2979" ./sonarr-search-only-validation.patch;
  radarr = patchPackage pkgs.radarr "6.3.0.10514" ./radarr-search-only-validation.patch;
}
