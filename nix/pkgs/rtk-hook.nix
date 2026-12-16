# Pre-generated rtk command-rewrite hooks for Claude Code and omp, produced offline
# from the pinned rtk binary (blueprint/ansible/tasks/agents.yml).
{ lib, stdenvNoCC, rtk }:
stdenvNoCC.mkDerivation {
  pname = "rtk-hook";
  version = rtk.version;
  dontUnpack = true;
  installPhase = ''
    export HOME="$TMPDIR/home"
    mkdir -p "$HOME/.claude" "$HOME/.omp/agent/extensions" "$out/share/rtk-hook"
    ${rtk}/bin/rtk init -g --hook-only --auto-patch
    ${rtk}/bin/rtk init -g --agent omp
    cp -a "$HOME/.claude" "$out/share/rtk-hook/claude"
    cp -a "$HOME/.omp" "$out/share/rtk-hook/omp"
  '';
  meta.description = "Pre-generated rtk command-rewrite hooks for Claude Code and omp";
}
