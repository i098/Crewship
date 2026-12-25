# A replaced /etc file comes back when a generation stops declaring it (blueprint/patches/system-manager).
# Upstream system-manager restored the .system-manager-backup only on deactivate: a switch, or a rollback through an
# older generation's bin/activate (blueprint/maintenance/crewship-pull), left the managed copy in /etc and the backup
# beside it. On an agents host this left a Nix /etc/docker/daemon.json behind for the distro dockerd.
# One VM runs the real engine on systemd: generation "replaces" takes over a copied file and a linked one with
# backups; generation "plain" declares neither. The VM runs the engine and builds nothing.
{ pkgs, system-manager }:
let
  gen = files: system-manager.lib.makeSystemConfig {
    modules = [{
      nixpkgs.hostPlatform = pkgs.stdenv.hostPlatform.system;
      system-manager.allowAnyDistro = true;
      environment.etc = { "crewship/kept.conf".text = "kept\n"; } // files;
    }];
  };
  plain = gen { };
  replaces = gen {
    "crewship/daemon.json" = { text = "managed\n"; mode = "0644"; replaceExisting = true; };
    "crewship/guard.timer" = { text = "managed\n"; replaceExisting = true; };
  };
  daemon = "/etc/crewship/daemon.json";
  linked = "/etc/crewship/guard.timer";
in
pkgs.testers.runNixOSTest {
  name = "crewship-system-manager-backups";
  nodes.host.virtualisation.additionalPaths = [ plain replaces ];
  testScript = ''
    host.wait_for_unit("multi-user.target")

    def host_files():
        host.succeed("mkdir -p /etc/crewship")
        host.succeed("printf original > ${daemon}")
        host.succeed("ln -sfn /usr/lib/crewship/original.timer ${linked}")

    def assert_originals():
        assert host.succeed("cat ${daemon}") == "original"
        assert host.succeed("readlink ${linked}").strip() == "/usr/lib/crewship/original.timer"
        host.fail("test -e ${daemon}.system-manager-backup -o -L ${daemon}.system-manager-backup")
        host.fail("test -e ${linked}.system-manager-backup -o -L ${linked}.system-manager-backup")

    def assert_kept():
        assert host.succeed("cat /etc/crewship/kept.conf") == "kept\n"

    host_files()
    host.succeed("${plain}/bin/activate")

    with subtest("a generation with replaceExisting backs the host files up"):
        host.succeed("${replaces}/bin/activate")
        assert host.succeed("cat ${daemon}") == "managed\n"
        assert host.succeed("cat ${daemon}.system-manager-backup") == "original"
        assert host.succeed("readlink ${linked}.system-manager-backup").strip() == "/usr/lib/crewship/original.timer"

    with subtest("rolling back to the earlier generation restores the originals"):
        host.succeed("${plain}/bin/activate")
        assert_originals()
        assert_kept()

    with subtest("switching away after a second switch restores them again"):
        host.succeed("${replaces}/bin/activate")
        host.succeed("${replaces}/bin/activate")
        assert host.succeed("cat ${daemon}") == "managed\n"
        host.succeed("${plain}/bin/activate")
        assert_originals()
        assert_kept()

    with subtest("deactivate still restores the originals"):
        host.succeed("${replaces}/bin/activate")
        host.succeed("${replaces}/bin/deactivate")
        assert_originals()
        host.fail("test -e /etc/crewship/kept.conf")
  '';
}
