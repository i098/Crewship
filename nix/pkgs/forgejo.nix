# Self-hosted Forgejo binary, verified at build time against its published SHA-256
# AND its OpenPGP detached signature by the pinned Forgejo release key
# (fingerprint EB114F5E6C0DC2BCDD183550A4B61A2DC5923710).
{ lib, stdenvNoCC, fetchurl, gnupg }:
let
  pin = (builtins.fromJSON (builtins.readFile ./pins.json)).tools.forgejo;
  binary = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  signature = fetchurl {
    url = pin.signature_url;
    sha256 = pin.signature_sha256;
  };
  releaseKey = ./keys/forgejo-release-key.asc;
in
stdenvNoCC.mkDerivation {
  pname = "forgejo";
  version = pin.version;
  dontUnpack = true;
  nativeBuildInputs = [ gnupg ];
  doCheck = true;
  checkPhase = ''
    export GNUPGHOME="$TMPDIR/gnupg"
    mkdir -p "$GNUPGHOME"
    chmod 700 "$GNUPGHOME"
    gpg --batch --dearmor --output "$TMPDIR/release-key.gpg" ${releaseKey}
    status="$(gpgv --status-fd 1 --keyring "$TMPDIR/release-key.gpg" ${signature} ${binary})"
    echo "$status"
    echo "$status" | grep -Eq "^[^ ]+ VALIDSIG .* ${pin.key_fingerprint}$" || {
      echo "forgejo: signature did not match release key ${pin.key_fingerprint}" >&2
      exit 1
    }
  '';
  installPhase = ''
    install -Dm755 ${binary} $out/bin/forgejo
  '';
  meta = {
    description = "Self-hosted Forgejo binary (GPG-verified against release key)";
    mainProgram = "forgejo";
  };
}
