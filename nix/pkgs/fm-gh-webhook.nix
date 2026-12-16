{ lib, rustPlatform }:
rustPlatform.buildRustPackage {
  pname = "fm-gh-webhook";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ../../apps/fm-gh-webhook;
    fileset = lib.fileset.unions [
      ../../apps/fm-gh-webhook/Cargo.toml
      ../../apps/fm-gh-webhook/Cargo.lock
      ../../apps/fm-gh-webhook/src
    ];
  };
  cargoLock.lockFile = ../../apps/fm-gh-webhook/Cargo.lock;
  meta.mainProgram = "fm-gh-webhook";
}
