# Use the SAME pkgs.gitleaks source and vendored dependency hash as the CLI.
# The parent gate must export GITLEAKS_INVENTORY=${inventoryScanner}/bin/inventory-scanner.
{ pkgs }:
pkgs.buildGoModule {
  pname = "gitleaks-inventory";
  inherit (pkgs.gitleaks) version src vendorHash;
  postPatch = ''
    mkdir -p cmd/inventory-scanner
    cp ${./inventory-scanner.go} cmd/inventory-scanner/main.go
    cp ${./inventory-scanner_test.go} cmd/inventory-scanner/main_test.go
  '';
  subPackages = [ "cmd/inventory-scanner" ];
  # Test ONLY our package; the authentic upstream CLI package is unmodified.
  checkPhase = ''
    runHook preCheck
    go test ./cmd/inventory-scanner
    runHook postCheck
  '';
  ldflags = [
    "-s"
    "-w"
  ];
}
