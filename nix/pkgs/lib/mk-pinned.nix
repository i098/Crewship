# Shared builders for pinned releases in nix/pkgs/pins.json.
{ lib, stdenvNoCC, fetchurl, unzip, xz, gnutar, autoPatchelfHook, makeWrapper, ca-bundle }:
let
  manifest = builtins.fromJSON (builtins.readFile ../pins.json);
  pins = manifest.tools;

  mkPinnedBinary =
    { name
    , autoPatchelf ? false
    , extraNativeBuildInputs ? [ ]
    , extraBuildInputs ? [ ]
    , wrapTrustEnv ? false
    , postInstall ? ""
    , mainProgram ? name
    , description ? "Pinned ${name} release (${pins.${name}.version})"
    }:
    let
      pin = pins.${name};
      src = fetchurl {
        url = pin.url;
        sha256 = pin.sha256;
      };
      asset = pin.asset or (baseNameOf pin.url);
      isZip = lib.hasSuffix ".zip" asset;
      isTar = lib.hasInfix ".tar." asset || lib.hasSuffix ".tgz" asset;
      installBins = lib.concatStringsSep "\n" (lib.mapAttrsToList (cmd: relPath: ''
        found=""
        for candidate in $unpackDir/${relPath}; do
          if [ -f "$candidate" ]; then
            found="$candidate"
            break
          fi
        done
        if [ -z "$found" ]; then
          echo "mkPinnedBinary(${name}): missing binary ${relPath} for ${cmd}" >&2
          exit 1
        fi
        install -Dm755 "$found" "$out/bin/${cmd}"
      '') (pin.binaries or { }));
      wrapCmds = lib.optionalString wrapTrustEnv (lib.concatStringsSep "\n" (map (cmd: ''
        wrapProgram "$out/bin/${cmd}" \
          --set SSL_CERT_FILE "${ca-bundle}/etc/ssl/certs/ca-bundle.crt" \
          --set REQUESTS_CA_BUNDLE "${ca-bundle}/etc/ssl/certs/ca-bundle.crt"
      '') (builtins.attrNames (pin.binaries or { }))));
    in
    stdenvNoCC.mkDerivation {
      pname = name;
      version = pin.version;
      inherit src;
      dontUnpack = true;
      nativeBuildInputs =
        lib.optionals isZip [ unzip ]
        ++ lib.optionals isTar [ gnutar xz ]
        ++ lib.optionals autoPatchelf [ autoPatchelfHook ]
        ++ lib.optionals wrapTrustEnv [ makeWrapper ]
        ++ extraNativeBuildInputs;
      buildInputs = extraBuildInputs;
      installPhase = ''
        runHook preInstall
        unpackDir="$TMPDIR/unpack"
        mkdir -p "$unpackDir" "$out/bin"
        ${if isZip then ''
          unzip -q "$src" -d "$unpackDir"
        '' else if isTar then ''
          tar -xf "$src" -C "$unpackDir"
        '' else ''
          cp "$src" "$unpackDir/${builtins.head (builtins.attrValues (pin.binaries or { ${name} = name; }))}"
        ''}
        ${installBins}
        ${postInstall}
        ${wrapCmds}
        runHook postInstall
      '';
      meta = {
        inherit description mainProgram;
      };
    };

  # Unpacks every locked tarball in nix/pkgs/locks/npm/<lockName>.json purely via fetchurl
  # and wraps every declared bin under pinned node (default, honoring emSign-free OpenSSL CA)
  # or pinned bun (for Bun-only packages such as omp). Fails if any declared bin is missing.
  mkPinnedNpmPackage =
    { name
    , lockName ? name
    , runtime ? "node"
    , node ? null
    , bun ? null
    , extraWrapperArgs ? ""
    , postInstall ? ""
    , description ? "Pinned npm tool ${name} (${pins.${name}.version})"
    }:
    let
      pin = pins.${name};
      lock = builtins.fromJSON (builtins.readFile (../locks/npm + "/${lockName}.json"));
      bins = lock.bins or { };
      binNames = builtins.attrNames bins;
      runner =
        if runtime == "bun" then
          assert bun != null; "${bun}/bin/bun"
        else
          assert node != null; "${node}/bin/node";
      runnerFlags =
        if runtime == "bun" then
          ''--set SSL_CERT_FILE "${ca-bundle}/etc/ssl/certs/ca-bundle.crt" --set NODE_EXTRA_CA_CERTS "${ca-bundle}/etc/ssl/certs/ca-bundle.crt"''
        else
          ''--set SSL_CERT_FILE "${ca-bundle}/etc/ssl/certs/ca-bundle.crt" --suffix NODE_OPTIONS " " "--no-use-system-ca --no-use-bundled-ca --use-openssl-ca"'';
      unpackAll = lib.concatMapStringsSep "\n" (p:
        let
          tb = fetchurl {
            url = p.url;
            hash = p.hash;
          };
        in ''
          mkdir -p "$out/lib/${p.path}"
          tar -xzf "${tb}" -C "$out/lib/${p.path}" --strip-components=1
        ''
      ) lock.packages;
      wrapBins = lib.concatStringsSep "\n" (lib.mapAttrsToList (bname: bpath: ''
        target="$out/lib/${bpath}"
        if [ ! -f "$target" ]; then
          echo "mkPinnedNpmPackage(${name}): declared bin ${bname} missing at $target" >&2
          exit 1
        fi
        makeWrapper "${runner}" "$out/bin/${bname}" \
          --add-flags "$target" \
          ${runnerFlags} \
          ${extraWrapperArgs}
      '') bins);
    in
    stdenvNoCC.mkDerivation {
      pname = name;
      version = pin.version;
      dontUnpack = true;
      nativeBuildInputs = [ gnutar makeWrapper ];
      installPhase = ''
        runHook preInstall
        mkdir -p "$out/lib"
        ${unpackAll}
        ${lib.optionalString (binNames != [ ]) ''
          mkdir -p "$out/bin"
          ${wrapBins}
        ''}
        ${postInstall}
        runHook postInstall
      '';
      meta = {
        inherit description;
      } // lib.optionalAttrs (binNames != [ ]) {
        mainProgram = if builtins.hasAttr name bins then name else builtins.head binNames;
      };
    };
in
{
  inherit pins mkPinnedBinary mkPinnedNpmPackage;
}
