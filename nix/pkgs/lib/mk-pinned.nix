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

  # Pinned npm registry tarball verified by SHA-256, wrapped with the pinned bun runtime
  # and filtered emSign-free CA bundle. Packages with transitive dependencies can supply
  # an offline node_modules tree or FOD; single-package tarballs run directly from $out/lib.
  mkPinnedNpmPackage =
    { name
    , binName ? name
    , bun
    , extraWrapperArgs ? ""
    , postInstall ? ""
    , description ? "Pinned npm tool ${name} (${pins.${name}.version})"
    }:
    let
      pin = pins.${name};
      src = fetchurl {
        url = pin.url;
        sha256 = pin.sha256;
      };
    in
    stdenvNoCC.mkDerivation {
      pname = name;
      version = pin.version;
      inherit src;
      nativeBuildInputs = [ gnutar makeWrapper ];
      unpackPhase = ''
        mkdir -p source
        tar -xzf "$src" -C source --strip-components=1
      '';
      installPhase = ''
        runHook preInstall
        mkdir -p "$out/lib/node_modules/${pin.package}" "$out/bin"
        cp -a source/. "$out/lib/node_modules/${pin.package}/"
        # Discover the package bin entry from package.json and wrap it with pinned bun + CA trust.
        entry=$(${bun}/bin/bun -e '
          const pkg = JSON.parse(await Bun.file(process.argv[1]).text());
          const bin = pkg.bin;
          if (typeof bin === "string") console.log(bin);
          else if (bin && typeof bin === "object") {
            console.log(bin[process.argv[2]] || Object.values(bin)[0] || "");
          }
        ' "$out/lib/node_modules/${pin.package}/package.json" "${binName}" 2>/dev/null || true)
        if [ -n "$entry" ] && [ -f "$out/lib/node_modules/${pin.package}/$entry" ]; then
          makeWrapper "${bun}/bin/bun" "$out/bin/${binName}" \
            --add-flags "$out/lib/node_modules/${pin.package}/$entry" \
            --set SSL_CERT_FILE "${ca-bundle}/etc/ssl/certs/ca-bundle.crt" \
            --set NODE_OPTIONS "--no-use-system-ca --no-use-bundled-ca --use-openssl-ca" \
            ${extraWrapperArgs}
        fi
        ${postInstall}
        runHook postInstall
      '';
      meta = {
        inherit description;
        mainProgram = binName;
      };
    };
in
{
  inherit pins mkPinnedBinary mkPinnedNpmPackage;
}
