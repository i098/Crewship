{ callPackage, socat }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "no-mistakes";
  wrapTrustEnv = true;
  postInstall = ''
    mv "$out/bin/no-mistakes" "$out/bin/.no-mistakes-inner"
    cat > "$out/bin/no-mistakes" <<EOF
#!/bin/sh
if [ -z "\''${FORGEJO_TOKEN-}" ] && [ -n "\''${FORGEJO_TOKEN_SOCKET-}" ] && [ -S "\$FORGEJO_TOKEN_SOCKET" ]; then
  FORGEJO_TOKEN="\$("${socat}/bin/socat" -u "UNIX-CONNECT:\$FORGEJO_TOKEN_SOCKET" - 2>/dev/null || true)"
  [ -z "\$FORGEJO_TOKEN" ] || export FORGEJO_TOKEN
fi
exec "$out/bin/.no-mistakes-inner" "\$@"
EOF
    chmod 0755 "$out/bin/no-mistakes"
  '';
}
