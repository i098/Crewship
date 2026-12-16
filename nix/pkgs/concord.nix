{ callPackage, stdenv, libGL, pipewire, libva, alsa-lib }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "concord";
  autoPatchelf = true; extraBuildInputs = [ libGL pipewire libva alsa-lib stdenv.cc.cc.lib ];
}
