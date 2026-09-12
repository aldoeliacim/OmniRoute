# Capability Lab research runtime.
#
# Keep project-specific dependencies here instead of growing the host's generic
# tool list. Missing tools on huitecoya are declared; never ad-hoc installed.
{ pkgs, ... }:
let
  # nixpkgs #499166: python3.12-doc currently crashes in Sphinx/docutils.
  # The interpreter output itself is healthy. Link only /bin so adding Python
  # to the NixOS system path never asks for the broken documentation derivation.
  python312Runtime = pkgs.buildEnv {
    name = "capability-lab-python312-runtime";
    paths = [ pkgs.python312 ];
    pathsToLink = [ "/bin" ];
  };
in
{
  environment.systemPackages = [
    python312Runtime
    pkgs.uv # Python environment/lock runner used by CI-repair fixtures
  ];
}
