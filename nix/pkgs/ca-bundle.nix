# Filtered Mozilla CA bundle with the four compromised emSign roots removed
# (GHSA-6q48-6c7w-9gw2, matching blueprint/ansible/tasks/preflight.yml).
{ lib, stdenvNoCC, cacert, python3 }:
stdenvNoCC.mkDerivation {
  pname = "crewship-ca-bundle";
  version = cacert.version;
  dontUnpack = true;
  nativeBuildInputs = [ python3 ];
  installPhase = ''
    mkdir -p $out/etc/ssl/certs
    python3 - "${cacert}/etc/ssl/certs/ca-bundle.crt" "$out/etc/ssl/certs/ca-bundle.crt" <<'PY'
    import re
    import ssl
    import sys
    from pathlib import Path

    src = Path(sys.argv[1]).read_text(encoding="utf-8")
    dst = Path(sys.argv[2])

    # Inspect every PEM certificate's real X.509 subject via OpenSSL (never relying on comments).
    pems = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", src, re.S)
    kept = []
    removed = 0
    for pem in pems:
        c = ssl.create_default_context(cadata=pem)
        certs = c.get_ca_certs()
        if any(re.search(r"emsign|emudhra", str(cert["subject"]), re.I) for cert in certs):
            removed += 1
            continue
        kept.append(pem)

    dst.write_text("\n\n".join(kept) + "\n", encoding="utf-8")

    # Verify with OpenSSL through Python ssl that zero emSign/eMudhra roots remain
    # and that the resulting bundle still holds a healthy Mozilla root store.
    ctx = ssl.create_default_context(cafile=str(dst))
    certs = ctx.get_ca_certs()
    blocked = [
        str(c["subject"])
        for c in certs
        if re.search(r"emsign|emudhra", str(c["subject"]), re.I)
    ]
    if blocked:
        sys.exit(f"emSign/eMudhra roots still trusted: {blocked}")
    if len(certs) < 100:
        sys.exit(f"unexpectedly small CA bundle: only {len(certs)} certificates")
    print(f"ca-bundle: kept {len(certs)} roots, removed {removed} emSign/eMudhra block(s)")
    PY
  '';
  meta.description = "Mozilla CA bundle with compromised emSign/eMudhra roots removed";
}
