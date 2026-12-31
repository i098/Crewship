{ pkgs, system-manager }:
let
  gen = extra: system-manager.lib.makeSystemConfig {
    modules = [
      ../system/blaze.nix
      {
        nixpkgs.hostPlatform = pkgs.stdenv.hostPlatform.system;
        system-manager.allowAnyDistro = true;
        _module.args.cs = {
          blaze = {
            enable = true;
            home = "/home/crew";
            uid = 1000;
            group = "crew";
            minMemory = "240G";
            cacheMount = "/var/cache/infinitary-blaze";
            outputMaxBytes = 64 * 1024 * 1024;
            outputMaxAgeMinutes = 720;
          };
          doc = { data_dir = ""; start_services = true; };
        };
        systemd.services.crewship-verify.serviceConfig = {
          Type = "oneshot";
          ExecStart = "${pkgs.coreutils}/bin/true";
        };
      }
      extra
    ];
  };
  installed = gen { };
  release = gen { systemd.services.infinitary-blaze-prune.environment.CREWSHIP_RELEASE = "next"; };
  health = "${pkgs.callPackage ../pkgs/crewship-pull.nix { }}/libexec/crewship-health";
in
pkgs.testers.runNixOSTest {
  name = "crewship-blaze-prune-slow-disk";
  nodes.host = {
    users.users.crew = { isNormalUser = true; uid = 1000; group = "crew"; };
    users.groups.crew.gid = 1000;
    environment.systemPackages = [ pkgs.lvm2 pkgs.e2fsprogs pkgs.jq ];
    virtualisation = {
      emptyDiskImages = [ 128 ];
      additionalPaths = [ installed release ];
    };
  };
  testScript = ''
    unit = "infinitary-blaze-prune.service"

    def state():
        out = host.succeed(f"systemctl show {unit} -p ActiveState,Result,InvocationID")
        return dict(line.split("=", 1) for line in out.strip().splitlines())

    def wait_for_state(name):
        host.wait_until_succeeds(f"systemctl show -p ActiveState --value {unit} | grep -qx {name}", timeout=60)

    def health(profile):
        return host.execute(
            "CREWSHIP_HEALTH_SETTLE=0 CREWSHIP_PULL_NIXOS_MARK=/none "
            f"CREWSHIP_PULL_SYSTEM_PROFILE={profile} ${health}"
        )

    def freeze_cold_disk_at(path):
        host.succeed(f"mkdir -p {path} && mount -o ro /dev/mapper/slow {path}")
        host.succeed("echo 3 > /proc/sys/vm/drop_caches && dmsetup suspend --noflush --nolockfs slow")

    def thaw(path):
        host.succeed("dmsetup resume slow")
        host.wait_until_succeeds(f"umount {path}", timeout=60)

    def start_blocked_run():
        host.succeed(f"systemctl start --no-block {unit}")
        host.wait_until_succeeds(
            f"grep -q '^State:.D' /proc/$(systemctl show -p MainPID --value {unit})/status", timeout=60
        )

    host.wait_for_unit("multi-user.target")
    host.succeed(
        "units=$(readlink -f /etc/systemd/system) && rm /etc/systemd/system && "
        "mkdir /etc/systemd/system && cp -a $units/. /etc/systemd/system/"
    )
    host.succeed(
        "dmsetup create slow --table \"0 $(blockdev --getsz /dev/vdb) linear /dev/vdb 0\" && "
        "mkfs.ext4 -q /dev/mapper/slow && mkdir -p /mnt && mount /dev/mapper/slow /mnt && "
        "mkdir -p /mnt/job/target && umount /mnt"
    )
    host.succeed("${installed}/bin/activate && systemctl is-active system-manager.target")
    host.succeed(f"systemctl stop infinitary-blaze-prune.timer && (systemctl stop {unit} || true) && systemctl reset-failed")

    with subtest("a run applies the size limit while a container mount under /tmp does not answer"):
        host.succeed(
            "for hours in 1 2 3; do d=/var/tmp/out-$hours; mkdir $d; head -c 40000000 /dev/zero > $d/blob; "
            "echo '{}' > $d/.blaze-record; touch -d \"-$hours hour\" $d/blob $d/.blaze-record $d; done; "
            "chown -R crew:crew /var/tmp/out-*"
        )
        freeze_cold_disk_at("/tmp/containerd-mount1")
        host.succeed(f"systemctl start {unit}", timeout=60)
        assert host.succeed("ls /var/tmp | grep ^out-").split() == ["out-1"]
        thaw("/tmp/containerd-mount1")

    with subtest("a release switch leaves a blocked run alone and stays healthy"):
        freeze_cold_disk_at("/var/tmp")
        host.succeed("systemctl start infinitary-blaze-prune.timer")
        start_blocked_run()
        running = state()
        assert health("${installed}") == (0, ""), health("${installed}")
        host.succeed("${release}/bin/activate")
        assert state() == running, f"{running} -> {state()}"
        assert health("${release}") == (0, ""), health("${release}")
        thaw("/var/tmp")
        wait_for_state("inactive")
        assert state()["Result"] == "success", state()

    with subtest("a run that hits its limit or exits with an error fails the health check"):
        host.succeed("systemctl stop infinitary-blaze-prune.timer")
        host.succeed(
            f"mkdir -p /run/systemd/system/{unit}.d && "
            f"printf '[Service]\\nTimeoutStartSec=5\\n' > /run/systemd/system/{unit}.d/99-test.conf && systemctl daemon-reload"
        )
        freeze_cold_disk_at("/var/tmp")
        start_blocked_run()
        wait_for_state("deactivating")
        assert health("${release}") == (1, f"{unit} is deactivating (timeout)\n"), health("${release}")
        thaw("/var/tmp")
        wait_for_state("failed")
        assert health("${release}") == (1, f"{unit} failed\n"), health("${release}")
        host.succeed(
            f"printf '[Service]\\nExecStart=\\nExecStart=${pkgs.coreutils}/bin/false\\n' > /run/systemd/system/{unit}.d/99-test.conf && "
            "systemctl daemon-reload"
        )
        host.fail(f"systemctl start {unit}")
        assert health("${release}") == (1, f"{unit} failed\n"), health("${release}")
  '';
}
