# Capability Lab research runtime.
#
# Keep project-specific dependencies here instead of growing the host's generic
# tool list. Missing tools on huitecoya are declared; never ad-hoc installed.
{ pkgs, ... }: {
  environment.systemPackages = [
    pkgs.python312 # exact interpreter used by the historical CI fixture
    pkgs.uv # Python environment/lock runner used by CI-repair fixtures
  ];
}
