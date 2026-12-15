# Private Python runtime with psutil >= 6 for the Chrome AXI bridge pruner
# (blueprint/ansible/tasks/browser_prune.yml).
{ lib, stdenvNoCC, python3, makeWrapper, ca-bundle }:
let
  py = python3.withPackages (p: [ p.psutil ]);
in
stdenvNoCC.mkDerivation {
  pname = "chrome-autoprune-python";
  version = python3.pkgs.psutil.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper ];
  doCheck = true;
  checkPhase = ''
    ${py}/bin/python3 -c '
    import psutil
    major = int(psutil.__version__.split(".")[0])
    assert major >= 6, f"psutil >= 6 required for Process.net_connections(), got {psutil.__version__}"
    assert hasattr(psutil.Process, "net_connections"), "Process.net_connections missing"
    '
  '';
  installPhase = ''
    mkdir -p $out/bin
    makeWrapper ${py}/bin/python3 $out/bin/chrome-autoprune-python \
      --set SSL_CERT_FILE "${ca-bundle}/etc/ssl/certs/ca-bundle.crt" \
      --set REQUESTS_CA_BUNDLE "${ca-bundle}/etc/ssl/certs/ca-bundle.crt"
  '';
  meta.mainProgram = "chrome-autoprune-python";
}
