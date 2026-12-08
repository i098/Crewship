{ lib, rustPlatform }:
rustPlatform.buildRustPackage {
  pname = "crewboard";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ../../apps/crewboard;
    fileset = lib.fileset.unions [
      ../../apps/crewboard/Cargo.toml
      ../../apps/crewboard/Cargo.lock
      ../../apps/crewboard/src
      ../../apps/crewboard/tests
    ];
  };
  cargoLock.lockFile = ../../apps/crewboard/Cargo.lock;
  meta.mainProgram = "crewboard";
}
