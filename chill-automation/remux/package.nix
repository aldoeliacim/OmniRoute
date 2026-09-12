{ pkgs, lib }:
let
  fixseek = pkgs.writeShellApplication {
    name = "fixseek.py";
    runtimeInputs = with pkgs; [
      ffmpeg
      mkvtoolnix-cli
      python3
    ];
    text = ''
      exec python3 ${./fixseek.py} "$@"
    '';
  };
  hook = pkgs.writeShellApplication {
    name = "chill-import-remux.sh";
    runtimeInputs = with pkgs; [
      coreutils
      util-linux
    ];
    text = ''
      export CHILL_FIXSEEK=${fixseek}/bin/fixseek.py
      ${lib.removePrefix "#!/usr/bin/env bash\n" (builtins.readFile ./chill-import-remux.sh)}
    '';
  };
in
{
  inherit fixseek hook;
}
