# The programs the test suite runs, pinned by flake.lock, so an Ubuntu runner and a NixOS host
# give every test the same tools (tests/host_path.py puts this bin folder before the system's).
# bubblewrap and fakeroot stay the host's: Ubuntu's AppArmor allows user namespaces only for
# /usr/bin/bwrap, and libfakeroot is preloaded into host programs built against the host glibc.
{ buildEnv, bashInteractive, coreutils, curl, diffutils, findutils, gawk, gitMinimal, gnugrep
, gnupg, gnused, gnutar, gzip, gitleaks, jq, patch, procps, unzip, util-linux, which, xz }:
buildEnv {
  name = "crewship-test-tools";
  paths = [
    bashInteractive coreutils curl diffutils findutils gawk gitMinimal gnugrep gnupg gnused
    gnutar gzip gitleaks jq patch procps unzip util-linux which xz
  ];
  pathsToLink = [ "/bin" ];
}
