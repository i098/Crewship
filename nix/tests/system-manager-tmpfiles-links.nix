# A switch or rollback to a generation that no longer declares an L+ tmpfiles symlink removes the link instead of
# leaving it dangling. On an agents host, rolling back from the narrower sudo rule left /usr/local/bin/sudo pointing at
# the removed /etc/crewship/infinitary-sudo.
# One VM runs the patched engine on systemd: withLink declares the Infinitary sudo shim and link; withoutLink declares
# neither. The VM runs the engine and builds nothing.
{ pkgs, system-manager }:
let
  gen = withLink: system-manager.lib.makeSystemConfig {
    modules = [{
      nixpkgs.hostPlatform = pkgs.stdenv.hostPlatform.system;
      system-manager.allowAnyDistro = true;
      environment.etc = {
        "crewship/kept.conf".text = "kept\n";
      } // (if withLink then {
        "crewship/infinitary-sudo".text = "#!/bin/sh\n";
      } else { });
      systemd.tmpfiles.rules =
        if withLink then [
          "L+ /usr/local/bin/sudo - root root - /etc/crewship/infinitary-sudo"
        ] else [ ];
    }];
  };
  withLink = gen true;
  withoutLink = gen false;
in
pkgs.testers.runNixOSTest {
  name = "crewship-system-manager-tmpfiles-links";
  nodes.host.virtualisation.additionalPaths = [ withLink withoutLink ];
  testScript = ''
    host.wait_for_unit("multi-user.target")
    host.succeed("mkdir -p /usr/local/bin")
    host.succeed("ln -sfn /nonexistent /usr/local/bin/crewship-user-link")

    with subtest("a switch creates the link its tmpfiles rule declares"):
        host.succeed("${withoutLink}/bin/activate")
        host.succeed("${withLink}/bin/activate")
        assert host.succeed("readlink /usr/local/bin/sudo").strip() == "/etc/crewship/infinitary-sudo"
        host.succeed("test -e /etc/crewship/infinitary-sudo")

    with subtest("rolling back to a generation without the link removes it"):
        host.succeed("${withoutLink}/bin/activate")
        host.fail("test -e /etc/crewship/infinitary-sudo")
        host.fail("test -L /etc/crewship/infinitary-sudo")
        host.fail("test -L /usr/local/bin/sudo")
        host.fail("test -e /usr/local/bin/sudo")
        assert host.succeed("cat /etc/crewship/kept.conf") == "kept\n"
        assert host.succeed("readlink /usr/local/bin/crewship-user-link").strip() == "/nonexistent"

    with subtest("deactivate removes the link too"):
        host.succeed("${withLink}/bin/activate")
        assert host.succeed("readlink /usr/local/bin/sudo").strip() == "/etc/crewship/infinitary-sudo"
        host.succeed("${withLink}/bin/deactivate")
        host.fail("test -e /etc/crewship/infinitary-sudo")
        host.fail("test -L /etc/crewship/infinitary-sudo")
        host.fail("test -L /usr/local/bin/sudo")
        host.fail("test -e /usr/local/bin/sudo")
  '';
}
