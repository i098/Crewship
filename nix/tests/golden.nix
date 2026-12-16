# Golden roles: the system and home configs of two example hosts, and a check that their unit list,
# /etc tree, and unported steps (nix/tests/golden.py) equal nix/tests/golden/<role>. The container proof runs the same
# listing with --live on a switched host. These roles are test fixtures with fake release pins and facts:
# never a host's config, and never pushed to the cache.
{ pkgs, system-manager, home-manager }:
let
  lib = pkgs.lib;
  # Pinned releases stand in for the run-time `crewship_latest` lookup.
  latest = {
    rex.version = "1.0.1";
    omp = "14.0.0";
    psutil = { version = "7.0.0"; sha256 = [ "0000000000000000000000000000000000000000000000000000000000000000" ]; };
  } // lib.genAttrs [ "obscura" "voxl" ] (_: {
    version = "1.0.0";
    assets.linux-x86_64 = { url = "https://example.invalid/asset"; sha256 = "0000000000000000000000000000000000000000000000000000000000000000"; };
  });
  roles = {
    # blueprint/config/default.yml as it is: an agent host.
    agent = { };
    # A fleet host: CI pool, iMessage and Signal bridges, crew board, desktop, browsers, guards, gateway.
    fleet = {
      profiles = { docker = true; desktop = true; fleet_guards = true; fleet_browsers = true; gateway = true; };
      runner_up.repos = [{ repo = "i098/crewship"; slots = 2; labels = [ "crewship" ]; }];
      imessage.owner = "+15550000000";
      board.github_sink = { repo = "i098/board"; issue = 7; };
      signal.account = "+15551234567";
    };
  };
  host = doc: {
    crewship = {
      config = doc;
      vars.crewship_latest = latest;
      facts = { processor_vcpus = 8; memtotal_mb = 16384; distribution_release = "noble"; };
    };
  };
  systemConfigs = lib.mapAttrs (_: doc: system-manager.lib.makeSystemConfig {
    modules = [ ../system/base.nix (host doc) ];
  }) roles;
  homeConfigurations = lib.mapAttrs (_: doc: home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ ../home/crew.nix (host doc) ];
  }) roles;
  # Evaluate host.nix directly via lib.evalModules so failed assertions are inspectable without throwing
  # (system-manager's makeSystemConfig wraps toplevel in returnIfNoAssertions, which throws on config access).
  evalHost = extraMod: lib.evalModules {
    modules = [
      {
        options.assertions = lib.mkOption {
          type = lib.types.listOf (lib.types.attrsOf lib.types.anything);
          default = [ ];
        };
        config._module.args.pkgs = pkgs;
      }
      ../system/host.nix
      (host { })
      extraMod
    ];
  };
  badHosts = {
    bad-arch = { mod = { crewship.host.architecture = "mips"; }; expect = "crewship.host.architecture"; };
    bad-os = { mod = { crewship.host.distributionVersion = "20.04"; }; expect = "Ubuntu 24.04 / 26.04"; };
    bad-data-dir = { mod = { crewship.config.data_dir = "auto"; }; expect = "crewship.config.data_dir"; };
    bad-home = { mod = { crewship.config.home = "/root"; }; expect = "crewship.config.home"; };
    bad-uid = { mod = { crewship.host.uid = 0; }; expect = "crewship.host.uid"; };
    bad-rust-ram-mount = { mod = { crewship.rustRamDisk.mountPoint = "/"; }; expect = "crewship.rustRamDisk.mountPoint"; };
    bad-rust-ram-thresholds = { mod = { crewship.rustRamDisk = { highPercent = 60; lowPercent = 80; }; }; expect = "lowPercent < highPercent"; };
  };
  badHostCheck = pkgs.runCommand "crewship-bad-host-assertions" { } (
    lib.concatStringsSep "\n" (lib.mapAttrsToList (name: spec:
      let
        eval = evalHost spec.mod;
        failed = lib.filter (a: !a.assertion) eval.config.assertions;
        matched = lib.any (a: lib.hasInfix spec.expect a.message) failed;
      in
      if !matched then
        throw "expected ${name} to fail assertion matching '${spec.expect}'"
      else
        "echo 'ok: ${name} rejected'"
    ) badHosts) + "\n" + lib.concatStringsSep "\n" (lib.mapAttrsToList (role: doc:
      let eval = evalHost { crewship.config = doc; };
      in
      if !(lib.all (a: a.assertion) eval.config.assertions) then
        throw "expected golden role ${role} assertions to pass"
      else
        "echo 'ok: golden ${role} assertions passed'"
    ) roles) + "\ntouch $out\n"
  );
  rustRamDiskCheck =
    let
      defaultUnits = systemConfigs.agent.config.environment.etc."systemd/system".source;
      customCfg = system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { })
          {
            crewship.rustRamDisk = {
              owner = "infworker";
              group = "infworker";
              uid = 987;
              gid = 977;
            };
          }
        ];
      };
      customUnits = customCfg.config.environment.etc."systemd/system".source;
      disabledCfg = system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { })
          { crewship.rustRamDisk.enable = false; }
        ];
      };
      disabledUnits = disabledCfg.config.environment.etc."systemd/system".source;
      mountName = "var-cache-infinitary\\x2drust\\x2dbuild.mount";
    in
    pkgs.runCommand "crewship-rust-ram-disk-check" { } ''
      # Default agent host: tmpfs mount, init oneshot, hourly prune timer and service gated by ConditionMemory=>=240G.
      mount_file='${defaultUnits}/${mountName}'
      test -e "$mount_file"
      grep -q 'ConditionMemory=>=240G' "$mount_file"
      grep -q 'What=tmpfs' "$mount_file"
      grep -q 'Where=/var/cache/infinitary-rust-build' "$mount_file"
      grep -q 'Type=tmpfs' "$mount_file"
      grep -q 'Options=size=24G,nr_inodes=2M,mode=0700,uid=1000,nosuid,nodev' "$mount_file"
      test -L '${defaultUnits}/system-manager.target.wants/${mountName}'
      test -L '${defaultUnits}/local-fs.target.wants/${mountName}'

      init_file='${defaultUnits}/infinitary-rust-build-init.service'
      test -e "$init_file"
      grep -q 'ConditionMemory=>=240G' "$init_file"
      grep -q 'ConditionPathIsMountPoint=/var/cache/infinitary-rust-build' "$init_file"
      test -L '${defaultUnits}/system-manager.target.wants/infinitary-rust-build-init.service'

      prune_svc='${defaultUnits}/infinitary-rust-prune.service'
      test -e "$prune_svc"
      grep -q 'ConditionMemory=>=240G' "$prune_svc"
      grep -q 'ConditionPathIsMountPoint=/var/cache/infinitary-rust-build' "$prune_svc"
      grep -q 'RequiresMountsFor=/var/cache/infinitary-rust-build' "$prune_svc"
      grep -q 'User=crew' "$prune_svc"
      grep -q 'Group=crew' "$prune_svc"
      grep -q 'ProtectSystem=strict' "$prune_svc"
      grep -q 'ReadWritePaths=/var/cache/infinitary-rust-build' "$prune_svc"
      grep -q 'NoNewPrivileges=true' "$prune_svc"
      grep -q 'MemoryMax=512M' "$prune_svc"
      grep -q 'Nice=10' "$prune_svc"

      prune_timer='${defaultUnits}/infinitary-rust-prune.timer'
      test -e "$prune_timer"
      grep -q 'ConditionMemory=>=240G' "$prune_timer"
      grep -q 'OnCalendar=hourly' "$prune_timer"
      grep -q 'RandomizedDelaySec=120' "$prune_timer"
      test -L '${defaultUnits}/system-manager.target.wants/infinitary-rust-prune.timer'

      # Custom owner/uid/gid (infworker 987:977).
      grep -q 'Options=size=24G,nr_inodes=2M,mode=0700,uid=987,gid=977,nosuid,nodev' '${customUnits}/${mountName}'
      grep -q 'User=infworker' '${customUnits}/infinitary-rust-prune.service'
      grep -q 'Group=infworker' '${customUnits}/infinitary-rust-prune.service'

      # Disabled omits all four units.
      ! test -e '${disabledUnits}/${mountName}'
      ! test -e '${disabledUnits}/infinitary-rust-build-init.service'
      ! test -e '${disabledUnits}/infinitary-rust-prune.service'
      ! test -e '${disabledUnits}/infinitary-rust-prune.timer'
      touch $out
    '';
in
{
  inherit systemConfigs homeConfigurations;
  checks = {
    bad-host-assertions = badHostCheck;
    rust-ram-disk = rustRamDiskCheck;
  } // lib.mapAttrs' (role: _: lib.nameValuePair "golden-${role}" (pkgs.runCommand "golden-${role}" { } ''
    ${pkgs.python3}/bin/python3 ${./golden.py} ${systemConfigs.${role}.config.crewship.rendered} \
      ${homeConfigurations.${role}.config.crewship.rendered} > listing
    diff -u ${./golden + "/${role}"} listing
    # Every rendered JSON config parses (a template header once leaked into the runner-up config, #1727).
    find ${homeConfigurations.${role}.config.crewship.rendered} -name '*.json' -exec ${pkgs.jq}/bin/jq empty {} +
    # No firstmate/state file is a home.file link: the Firstmate watcher refuses a symlink check (#1738).
    [ -z "$(find ${homeConfigurations.${role}.config.home-files} -path '*/firstmate/state/*')" ]
    touch $out
  '')) roles;
}
