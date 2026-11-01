{ pkgs, lib, ... }:
let
  codex = pkgs.stdenvNoCC.mkDerivation {
    pname = "codex";
    version = "0.166.0";
    src = pkgs.fetchurl {
      url = "https://github.com/openai/codex/releases/download/rust-v0.166.0/codex-package-x86_64-unknown-linux-musl.tar.gz";
      hash = "sha256-HUSyi8SsmTfX01MiZLqmilB842SVag1Ou4VvMxze4lQ=";
    };
    sourceRoot = ".";
    dontBuild = true;
    dontStrip = true;
    installPhase = ''
      runHook preInstall
      mkdir -p $out
      cp -a bin codex-package.json codex-path codex-resources $out/
      runHook postInstall
    '';
    doInstallCheck = true;
    installCheckPhase = ''
      $out/bin/codex --version | grep -F 'codex-cli 0.166.0'
      test -x $out/bin/codex-code-mode-host
      test -x $out/bin/codex-exec-server
      test -x $out/codex-resources/bwrap
    '';
    meta = {
      description = "OpenAI Codex CLI, complete upstream release package";
      homepage = "https://github.com/openai/codex";
      license = lib.licenses.asl20;
      platforms = [ "x86_64-linux" ];
      mainProgram = "codex";
    };
  };
in
{
  environment.systemPackages = [ codex ];
}
