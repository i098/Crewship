{ lib, rustPlatform }:
rustPlatform.buildRustPackage {
  pname = "fm-token-accel";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ../../apps/fm-token-accel;
    fileset = lib.fileset.unions [
      ../../apps/fm-token-accel/Cargo.toml
      ../../apps/fm-token-accel/Cargo.lock
      ../../apps/fm-token-accel/src
    ];
  };
  cargoLock.lockFile = ../../apps/fm-token-accel/Cargo.lock;
  meta.mainProgram = "fm-token-accel";
}
