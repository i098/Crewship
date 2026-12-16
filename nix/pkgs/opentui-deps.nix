# Locked OpenTUI (@opentui/core 0.6.6) production dependencies for tools/schedules
# and the six terminal panes (usage-tui, crewboard-tui, browser-tui, fleet-health,
# runs-tui, lavish-tui), pinned by the exact SRI hashes in tools/schedules/bun.lock.
{ lib, stdenvNoCC, fetchurl, gnutar }:
let
  pkg = name: version: hash:
    let
      base = lib.last (lib.splitString "/" name);
    in
    {
      inherit name;
      tarball = fetchurl {
        url = "https://registry.npmjs.org/${name}/-/${base}-${version}.tgz";
        inherit hash;
      };
    };
  deps = [
    (pkg "@opentui/core" "0.6.6" "sha512-GhlGB8iG4YDzL6hIaxAYUZpHXDy76sQKuI6mQiCFCKXjfv6xH53pEcPX5gn+qYYYPjfjSaUevAVZBaS5Srtl/g==")
    (pkg "@opentui/core-linux-x64" "0.6.6" "sha512-MNAAsU2+ywpYfJkZ+EYr02nh0yc9egBWRCFAcKvZiYiCbxCoSTmO1c03LbUMlZ/zUlYOi5ZtwzSNi6rhrQZNkw==")
    (pkg "ansi-regex" "6.4.0" "sha512-KzTVk2tCWAHtYrvvvaP8bJKJq2pVinhLcGEQdtLIYPbmNGNyYe8QwNaTUYQp2J7/vIsUKt5QCqAfUkYyG9DkOw==")
    (pkg "bun-ffi-structs" "0.3.1" "sha512-3gM7PpVWLyrwxWjcilSiGuhWanhZivvo6l0u573NziPH6f/gwk6McbaYgn7oJWov6pKGRTDbrg94W5DcJsKTtQ==")
    (pkg "diff" "9.0.0" "sha512-svtcdpS8CgJyqAjEQIXdb3OjhFVVYjzGAPO8WGCmRbrml64SPw/jJD4GoE98aR7r25A0XcgrK3F02yw9R/vhQw==")
    (pkg "emoji-regex" "10.6.0" "sha512-toUI84YS5YmxW219erniWD0CIVOo46xGKColeNQRgOzDorgBi1v4D71/OFzgD9GO2UGKIv1C3Sp8DAn0+j5w7A==")
    (pkg "get-east-asian-width" "1.7.0" "sha512-XjH1AECxf0giL2V1aU8vKyRR2ppRUb5c0EvT7zuJTokQ74bNo52zOtghqdWIqrhUD79fo3x0WfKZdOqxF6LG1Q==")
    (pkg "marked" "17.0.1" "sha512-boeBdiS0ghpWcSwoNm/jJBwdpFaMnZWRzjA6SkUMYb40SVaN1x7mmfGKp0jvexGcx+7y2La5zRZsYFZI6Qpypg==")
    (pkg "string-width" "7.2.0" "sha512-tsaTIkKW9b4N+AEj+SVA+WhJzV7/zMhcSu78mLKWSk7cXMOSHsBKFWUs0fWwq8QyK3MgJBQRX6Gbi4kYbdvGkQ==")
    (pkg "strip-ansi" "7.2.0" "sha512-yDPMNjp4WyfYBkHnjIRLfca1i6KMyGCtsVgoKe/z1+6vukgaENdgGBZt+ZmKPc4gavvEZ5OgHfHdrazhgNyG7w==")
    (pkg "web-tree-sitter" "0.25.10" "sha512-Y09sF44/13XvgVKgO2cNDw5rGk6s26MgoZPXLESvMXeefBf7i6/73eFurre0IsTW6E14Y0ArIzhUMmjoc7xyzA==")
  ];
  unpackAll = lib.concatMapStringsSep "\n" (d: ''
    mkdir -p "$out/lib/node_modules/${d.name}"
    tar -xzf "${d.tarball}" -C "$out/lib/node_modules/${d.name}" --strip-components=1
  '') deps;
in
stdenvNoCC.mkDerivation {
  pname = "opentui-deps";
  version = "0.6.6";
  dontUnpack = true;
  nativeBuildInputs = [ gnutar ];
  installPhase = ''
    mkdir -p "$out/lib/node_modules"
    ${unpackAll}
  '';
  meta.description = "Locked OpenTUI 0.6.6 production dependencies for Crewship schedules and terminal panes";
}
