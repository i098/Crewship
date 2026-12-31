# The release gate for NixOS hosts (`nix flake check` runs it): one VM boots the flake's NixOS module with the
# agents and firstmate profiles enabled and checks that
# - the system and the crew home come up healthy (crewship-health: system-manager.target, no failed unit, crewship-verify)
# - crewship-pull switches to a second generation and keeps it when it is healthy
# - a generation with a failing unit is rolled back: the profile and /etc are the earlier generation's again,
#   and a second pull tick on that commit is a no-op
# - a second failing generation with a stale bad generation above good still rolls back to the exact saved good generation
# - a manual profile rollback reaches the first generation
# The offline VM skips only home.activation.runtimeTools (omp marketplace plugins fetched from the network).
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
  ubuntuKvmPermissions = ''
    KERNEL=="kvm", GROUP="kvm", MODE="0660", OPTIONS+="static_node=kvm"
  '';
  kvmBuild = name: "NIX_REMOTE=daemon nix-build --max-jobs 1 --no-out-link ${pkgs.writeText "kvm-${name}.nix" ''
    derivation {
      name = "kvm-${name}";
      system = "${pkgs.stdenv.hostPlatform.system}";
      requiredSystemFeatures = [ "kvm" ];
      builder = "''${builtins.storePath "${pkgs.bash}"}/bin/bash";
      args = [ "-c" "[[ -r /dev/kvm && -w /dev/kvm ]] || { echo kvm-refused; exit 1; }; echo ok > $out" ];
    }
  ''} 2>&1";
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
        bad2 = (extendModules { modules = [ (marker "4") broken ]; }).config.system.build.toplevel;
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
          config.profiles = { agents = true; firstmate = true; };
          facts = { processor_vcpus = 2; memtotal_mb = 4096; swaptotal_mb = 0; };
        };
        home-manager.users.crew.imports = [
          ({ lib, ... }: {
            home.activation.runtimeTools =
              lib.mkForce (lib.hm.dag.entryAfter [ "linkGeneration" ] "");
          })
        ];
        systemd.services.home-manager-crew.serviceConfig.TimeoutStartSec = lib.mkForce "15min";
        nix.settings.substituters = lib.mkForce [ ];
        services.udev.extraRules = ubuntuKvmPermissions;
        virtualisation = {
          cores = 4;
          memorySize = 4096;
          additionalPaths = [ gens.good gens.bad gens.bad2 ];
        };
        environment.systemPackages = [ (pkgs.callPackage ../pkgs/crewship-pull.nix { }) pkgs.git pkgs.jq ];
      };
    };
  testScript = { nodes, ... }:
    let
      gens = nodes.host.crewshipTest;
      pull = "${pkgs.callPackage ../pkgs/crewship-pull.nix { }}/bin/crewship-pull";
      profile = "readlink -f /nix/var/nix/profiles/system";
    in
    ''
      host.succeed("nix-env -p /nix/var/nix/profiles/system --set /run/current-system")
      host.wait_for_unit("multi-user.target")
      host.wait_for_unit("home-manager-crew.service")
      host.succeed("systemctl is-active system-manager.target")
      host.succeed(
          "install -d -m 0700 -o crew -g crew /home/crew/.config/infinitary/work/app && "
          "printf '#!/bin/sh\necho \"infinitary 0.8.23\"\n' > /home/crew/.config/infinitary/work/app/infinitary.AppImage && "
          "chmod 0755 /home/crew/.config/infinitary/work/app/infinitary.AppImage && "
          "chown crew:crew /home/crew/.config/infinitary/work/app/infinitary.AppImage"
      )
      host.succeed("crewship-verify")
      host.succeed("test -d /home/crew/Dev/firstmate/.git")
      host.succeed("su -s /bin/sh crew -c 'XDG_RUNTIME_DIR=/run/user/$(id -u crew) systemctl --user is-active rex.socket'")
      host.succeed("su -s /bin/sh crew -c 'XDG_RUNTIME_DIR=/run/user/$(id -u crew) systemctl --user is-active chrome-autoprune.timer'")
      host.succeed("su -s /bin/sh crew -c 'XDG_RUNTIME_DIR=/run/user/$(id -u crew) systemctl --user start fm-main-dead-man-switch.service'")
      host.fail("su -s /bin/sh crew -c 'XDG_RUNTIME_DIR=/run/user/$(id -u crew) journalctl --user -u fm-main-dead-man-switch.service -n 20' | grep -q 'status=127'")
      host.succeed("grep -qx 'MemoryMin=512M' /etc/systemd/user/app.slice.d/60-crewship-memory.conf")
      host.succeed("grep -qx 'MemoryMin=512M' /etc/systemd/user/infinitary.service.d/60-crewship-memory.conf")
      host.succeed("grep -qx 'OOMScoreAdjust=-900' /etc/systemd/user/infinitary.service.d/60-crewship-memory.conf")
      host.succeed("grep -qx 'X-StopOnRemoval=false' /etc/systemd/system/tmp.mount")
      host.succeed("systemctl show -p ExecStartPost user-runtime-dir@1000.service | grep -q crewship-tmp-quota")
      host.succeed("systemctl start user-runtime-dir@1000.service")
      host.succeed("systemctl start crewship-tmp-quota.service")
      host.fail("${pkgs.openssl}/bin/openssl storeutl -noout -text -certs /etc/ssl/certs/ca-certificates.crt | grep -qi 'Subject:.*\\(emsign\\|emudhra\\)'")
      first = host.succeed("${profile}").strip()

      with subtest("a sandboxed Nix build opens /dev/kvm under Ubuntu's permissions"):
          assert host.succeed("stat -c '%U:%G %a' /dev/kvm").strip() == "root:kvm 660"
          host.succeed("${kvmBuild "booted"}")
          host.succeed("setfacl -x g:nixbld /dev/kvm")
          assert "kvm-refused" in host.fail("${kvmBuild "refused"}")
          host.succeed("systemd-tmpfiles --create --prefix=/dev/kvm")
          host.succeed("${kvmBuild "switched"}")

      host.succeed(
          "git init --bare -b release /tmp/fleet.git && "
          "mkdir -p /var/lib/crewship-pull /tmp/fleet-work /tmp/test-bin && "
          "git clone /tmp/fleet.git /var/lib/crewship-pull/fleet && "
          "git clone /tmp/fleet.git /tmp/fleet-work && "
          "git -C /tmp/fleet-work config user.name Test && "
          "git -C /tmp/fleet-work config user.email test@example.invalid"
      )
      host.succeed(
          "cat > /tmp/test-bin/nix <<'EOF'\n"
          "#!/bin/sh\n"
          "if [ \"$1\" = build ]; then\n"
          "  for arg in \"$@\"; do ref=$arg; done\n"
          "  src=''${ref#path:}; src=''${src%%#*}\n"
          "  cat \"$src/target\"\n"
          "  exit 0\n"
          "fi\n"
          "exec /run/current-system/sw/bin/nix \"$@\"\n"
          "EOF\n"
          "chmod 0755 /tmp/test-bin/nix"
      )

      def push_release(name, store_path):
          host.succeed(
              f"printf '{store_path}\\n' > /tmp/fleet-work/target && "
              f"printf '{{ description = \"{name}\"; outputs = {{ self }}: {{}}; }}\\n' > /tmp/fleet-work/flake.nix && "
              "git -C /tmp/fleet-work add target flake.nix && "
              f"git -C /tmp/fleet-work commit -q -m '{name}' && "
              "git -C /tmp/fleet-work push -q origin HEAD:release"
          )

      def run_pull(expect_ok=True):
          cmd = (
              "PATH=/tmp/test-bin:$PATH "
              "CREWSHIP_PULL_FLEET=local/fleet "
              "CREWSHIP_PULL_HOST=host "
              "CREWSHIP_PULL_USER=crew "
              "CREWSHIP_PULL_SETTLE=2 "
              "STATE_DIRECTORY=/var/lib/crewship-pull "
              "${pull} 2>&1"
          )
          return host.succeed(cmd) if expect_ok else host.fail(cmd)

      with subtest("a healthy generation stays via crewship-pull"):
          push_release("good", "${gens.good}")
          out = run_pull(expect_ok=True)
          assert "healthy" in out, out
          host.succeed("grep -qx 2 /etc/crewship/generation")
          assert host.succeed("${profile}").strip() == "${gens.good}"
          good_gen = host.succeed("readlink ${profile}").strip()

      with subtest("a generation with a failed unit is rolled back and not retried"):
          push_release("bad", "${gens.bad}")
          out = run_pull(expect_ok=False)
          assert "rolling back" in out, out
          assert host.succeed("${profile}").strip() == "${gens.good}"
          assert host.succeed("readlink ${profile}").strip() == good_gen
          host.succeed("grep -qx 2 /etc/crewship/generation")
          host.fail("systemctl is-active crewship-test-broken.service")
          host.succeed("crewship-verify")
          retry_out = run_pull(expect_ok=True)
          assert "rolling back" not in retry_out and "switch:" not in retry_out, retry_out

      with subtest("a second failing generation rolls back to exact saved gen above stale bad gen"):
          push_release("bad2", "${gens.bad2}")
          out = run_pull(expect_ok=False)
          assert "rolling back" in out, out
          assert host.succeed("${profile}").strip() == "${gens.good}"
          assert host.succeed("readlink ${profile}").strip() == good_gen
          host.succeed("grep -qx 2 /etc/crewship/generation")
          host.fail("systemctl is-active crewship-test-broken.service")
          host.succeed("crewship-verify")

      with subtest("a manual rollback reaches the first generation"):
          host.succeed("nix-env -p /nix/var/nix/profiles/system --rollback")
          host.succeed("/nix/var/nix/profiles/system/bin/switch-to-configuration switch")
          assert host.succeed("${profile}").strip() == first
          host.succeed("grep -qx 1 /etc/crewship/generation")
    '';
}
