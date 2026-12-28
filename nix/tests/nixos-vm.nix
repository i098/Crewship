# The release gate for NixOS hosts (`nix flake check` runs it): one VM boots the flake's NixOS module and checks that
# - the system and the crew home come up healthy (crewship-health: system-manager.target, no failed unit, crewship-verify)
# - crewship-nixos-switch switches to a second generation and keeps it when it is healthy
# - a generation with a failing unit is rolled back: the profile and /etc are the earlier generation's again
# - a manual profile rollback reaches the first generation
# The host document turns the agents and firstmate profiles off: their home switch fetches tools and a checkout from the
# network, and the VM has no network.
{ pkgs, nixosModule }:
let
  # mkOverride 90 beats the first generation's plain definition.
  marker = gen: { lib, ... }: { environment.etc."crewship/generation".text = lib.mkOverride 90 gen; };
  broken = {
    systemd.services.crewship-test-broken = {
      wantedBy = [ "system-manager.target" ];
      serviceConfig = { Type = "oneshot"; RemainAfterExit = true; ExecStart = "${pkgs.coreutils}/bin/false"; };
    };
  };
in
pkgs.testers.runNixOSTest {
  name = "crewship-nixos-host";
  node.pkgsReadOnly = false;
  nodes.host = { lib, extendModules, ... }:
    let
      # Each later generation is this configuration plus one module, so the VM store holds almost all of it already.
      gens = {
        good = (extendModules { modules = [ (marker "2") ]; }).config.system.build.toplevel;
        bad = (extendModules { modules = [ (marker "3") broken ]; }).config.system.build.toplevel;
      };
    in
    {
      imports = [ nixosModule ];
      # The test script reads the generations from this option: a file in /etc would put each generation inside itself.
      options.crewshipTest = lib.mkOption { internal = true; readOnly = true; default = gens; };
      config = {
        environment.etc."crewship/generation".text = "1";
        system.stateVersion = "26.11";
        # The test framework leaves switch-to-configuration out unless a test asks for it.
        system.switch.enable = true;
        # The VM boots its kernel directly; a switch must not try to install GRUB on the VM disk.
        boot.loader.grub.enable = false;
        crewship = {
          config.profiles = { agents = false; firstmate = false; };
          facts = { processor_vcpus = 2; memtotal_mb = 4096; swaptotal_mb = 0; };
        };
        # The VM builds nothing and reaches no cache: every generation it switches to is in its store already.
        nix.settings.substituters = lib.mkForce [ ];
        virtualisation = {
          cores = 2;
          memorySize = 4096;
          additionalPaths = [ gens.good gens.bad ];
        };
        environment.systemPackages = [ (pkgs.callPackage ../pkgs/crewship-pull.nix { }) ];
      };
    };
  testScript = { nodes, ... }:
    let
      gens = nodes.host.crewshipTest;
      switch = "CREWSHIP_HEALTH_SETTLE=2 ${pkgs.callPackage ../pkgs/crewship-pull.nix { }}/libexec/crewship-nixos-switch";
      profile = "readlink -f /nix/var/nix/profiles/system";
    in
    ''
      # A test VM boots its toplevel directly; an installed host has it as the system profile's first generation.
      host.succeed("nix-env -p /nix/var/nix/profiles/system --set /run/current-system")
      host.wait_for_unit("multi-user.target")
      host.wait_for_unit("home-manager-crew.service")
      host.succeed("systemctl is-active system-manager.target")
      host.succeed("crewship-verify")
      host.succeed("grep -qx 'MemoryMin=512M' /etc/systemd/user/app.slice.d/60-crewship-memory.conf")
      host.succeed("grep -qx 'MemoryMin=512M' /etc/systemd/user/infinitary.service.d/60-crewship-memory.conf")
      host.succeed("grep -qx 'OOMScoreAdjust=-900' /etc/systemd/user/infinitary.service.d/60-crewship-memory.conf")
      host.succeed("grep -qx 'X-StopOnRemoval=false' /etc/systemd/system/tmp.mount")
      host.succeed("systemctl show -p ExecStartPost user-runtime-dir@1000.service | grep -q crewship-tmp-quota")
      host.succeed("systemctl start user-runtime-dir@1000.service")
      host.succeed("systemctl start crewship-tmp-quota.service")
      # GHSA-6q48-6c7w-9gw2: the system trust store keeps no emSign or eMudhra root.
      host.fail("${pkgs.openssl}/bin/openssl storeutl -noout -text -certs /etc/ssl/certs/ca-certificates.crt | grep -qi 'Subject:.*\\(emsign\\|emudhra\\)'")
      first = host.succeed("${profile}").strip()

      with subtest("a healthy generation stays"):
          host.succeed("${switch} ${gens.good}")
          host.succeed("grep -qx 2 /etc/crewship/generation")
          assert host.succeed("${profile}").strip() == "${gens.good}"

      with subtest("a generation with a failed unit is rolled back"):
          out = host.fail("${switch} ${gens.bad} 2>&1")
          assert "rolling back" in out, out
          assert host.succeed("${profile}").strip() == "${gens.good}"
          host.succeed("grep -qx 2 /etc/crewship/generation")
          host.fail("systemctl is-active crewship-test-broken.service")
          host.succeed("systemctl is-active system-manager.target")
          host.succeed("crewship-verify")

      with subtest("a manual rollback reaches the first generation"):
          host.succeed("nix-env -p /nix/var/nix/profiles/system --rollback")
          host.succeed("/nix/var/nix/profiles/system/bin/switch-to-configuration switch")
          assert host.succeed("${profile}").strip() == first
          host.succeed("grep -qx 1 /etc/crewship/generation")
    '';
}
