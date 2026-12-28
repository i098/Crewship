{ lib, pkgs, stdenvNoCC }:
let
  pin = (builtins.fromJSON (builtins.readFile ./pins.json)).tools.blaze;
  sourceVersion = "0.20261105.4";
  patchedBlaze =
    assert lib.assertMsg (pin.version == sourceVersion)
      "blaze ${pin.version} has no vendored patch set; the vendored source is ${sourceVersion}";
    import ./blaze-x86_64-linux/blaze.nix { inherit pkgs; };
in
stdenvNoCC.mkDerivation {
  pname = "blaze";
  version = sourceVersion;

  dontUnpack = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/bin"
    ln -s ${patchedBlaze}/bin/.blaze-wrapped "$out/bin/blaze-bin"
    ln -s ${patchedBlaze}/bin/blaze "$out/bin/blaze"
    ln -s ${patchedBlaze}/bin/blaze-engine "$out/bin/blaze-engine"
    runHook postInstall
  '';

  passthru.patched = patchedBlaze;

  meta = {
    description = "Patched Blaze release (${sourceVersion})";
    platforms = [ "x86_64-linux" ];
    mainProgram = "blaze-bin";
  };
}
