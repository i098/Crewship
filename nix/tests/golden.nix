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
  # Bounded formal-verification check for the Nix firewall ruleset generator and edge assertions.
  # Rule: every ruleset the module can produce lets SSH in on the tailnet.
  mkFirewallRuleset = import ../system/firewall-ruleset.nix { inherit lib; };
  boundedPortSets = [
    [ 22 ]
    [ 2222 ]
    [ 22 2222 ]
    [ 22 2222 22220 ]
    [ 22 22 ]
    [ 1 ]
    [ 65535 ]
    [ 1 65535 ]
  ];
  boundedValidCases = lib.concatMap (sshPorts:
    lib.concatMap (tailscale:
      lib.concatMap (sshOnTailnetOnly:
        lib.optional (!sshOnTailnetOnly || tailscale) {
          inherit sshPorts tailscale sshOnTailnetOnly;
          file = pkgs.writeText "fw-${lib.concatMapStringsSep "-" toString sshPorts}-ts${if tailscale then "1" else "0"}-to${if sshOnTailnetOnly then "1" else "0"}.nft"
            (mkFirewallRuleset { inherit sshPorts tailscale sshOnTailnetOnly; });
        }
      ) [ false true ]
    ) [ false true ]
  ) boundedPortSets;
  boundedInvalidCases =
    (map (sshPorts: { inherit sshPorts; tailscale = false; sshOnTailnetOnly = true; }) boundedPortSets)
    ++ [
      { sshPorts = [ ]; tailscale = false; sshOnTailnetOnly = false; }
      { sshPorts = [ 0 ]; tailscale = true; sshOnTailnetOnly = false; }
      { sshPorts = [ 65536 ]; tailscale = true; sshOnTailnetOnly = false; }
    ];
  invalidRejected = lib.all (c: !(builtins.tryEval (builtins.deepSeq (mkFirewallRuleset c) true)).success) boundedInvalidCases;
  boundedManifest = pkgs.writeText "firewall-bounded-manifest.json" (builtins.toJSON (map (c: {
    file = "${c.file}";
    inherit (c) sshPorts tailscale sshOnTailnetOnly;
  }) boundedValidCases));
  badHosts = {
    bad-arch = { mod = { crewship.host.architecture = "mips"; }; expect = "crewship.host.architecture"; };
    bad-os = { mod = { crewship.host.distributionVersion = "20.04"; }; expect = "Ubuntu 24.04 / 26.04"; };
    bad-data-dir = { mod = { crewship.config.data_dir = "auto"; }; expect = "crewship.config.data_dir"; };
    bad-home = { mod = { crewship.config.home = "/root"; }; expect = "crewship.config.home"; };
    bad-uid = { mod = { crewship.host.uid = 0; }; expect = "crewship.host.uid"; };
    bad-rust-ram-mount = { mod = { crewship.rustRamDisk.mountPoint = "/"; }; expect = "crewship.rustRamDisk.mountPoint"; };
    bad-rust-ram-uid = { mod = { crewship.rustRamDisk.uid = 0; }; expect = "crewship.rustRamDisk.uid"; };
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
          { crewship.rustRamDisk.uid = 987; }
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
      assertUnit = cond: msg: if cond then true else throw "rust-ram-disk check failed: ${msg}";
      evalOk =
        assertUnit (systemConfigs.agent.config.systemd.units ? ${mountName}) "default mount unit missing"
        && assertUnit (lib.hasInfix "ConditionMemory=>=240G" systemConfigs.agent.config.systemd.units.${mountName}.text) "default mount missing ConditionMemory"
        && assertUnit (lib.hasInfix "uid=1000" systemConfigs.agent.config.systemd.units.${mountName}.text) "default mount missing uid=1000"
        && assertUnit (lib.hasInfix "User=1000" systemConfigs.agent.config.systemd.units."infinitary-rust-prune.service".text) "default prune missing User=1000"
        && assertUnit (lib.hasInfix "uid=987" customCfg.config.systemd.units.${mountName}.text) "custom mount missing uid=987"
        && assertUnit (lib.hasInfix "User=987" customCfg.config.systemd.units."infinitary-rust-prune.service".text) "custom prune missing User=987"
        && assertUnit (!(disabledCfg.config.systemd.units ? ${mountName})) "disabled config still emits mount unit"
        && assertUnit (!(disabledCfg.config.systemd.units ? "infinitary-rust-prune.service")) "disabled config still emits prune service"
        && assertUnit (!(disabledCfg.config.systemd.units ? "infinitary-rust-prune.timer")) "disabled config still emits prune timer";
    in
    assert evalOk;
    pkgs.runCommand "crewship-rust-ram-disk-check" { } ''
      # Default agent host: tmpfs mount, hourly prune timer and service gated by ConditionMemory=>=240G.
      mount_file='${defaultUnits}/${mountName}'
      test -e "$mount_file"
      grep -q 'ConditionMemory=>=240G' "$mount_file"
      grep -q 'What=tmpfs' "$mount_file"
      grep -q 'Where=/var/cache/infinitary-rust-build' "$mount_file"
      grep -q 'Type=tmpfs' "$mount_file"
      grep -q 'Options=size=24G,nr_inodes=2M,mode=0700,uid=1000,nosuid,nodev' "$mount_file"
      test -L '${defaultUnits}/system-manager.target.wants/${mountName}'
      test -L '${defaultUnits}/local-fs.target.wants/${mountName}'

      prune_svc='${defaultUnits}/infinitary-rust-prune.service'
      test -e "$prune_svc"
      grep -q 'ConditionMemory=>=240G' "$prune_svc"
      grep -q 'ConditionPathIsMountPoint=/var/cache/infinitary-rust-build' "$prune_svc"
      grep -q 'RequiresMountsFor=/var/cache/infinitary-rust-build' "$prune_svc"
      grep -q 'User=1000' "$prune_svc"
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

      # Custom crew-session UID override (uid 987).
      grep -q 'Options=size=24G,nr_inodes=2M,mode=0700,uid=987,nosuid,nodev' '${customUnits}/${mountName}'
      grep -q 'User=987' '${customUnits}/infinitary-rust-prune.service'

      # Disabled omits all three units (use `test ! -e`, never `! test -e`, so set -e catches regressions).
      test ! -e '${disabledUnits}/${mountName}'
      test ! -e '${disabledUnits}/infinitary-rust-prune.service'
      test ! -e '${disabledUnits}/infinitary-rust-prune.timer'
      touch $out
    '';
  badEdgeConfigs = {
    empty-ssh-ports = { mod = { crewship.host.sshPorts = [ ]; }; expect = "crewship.host.sshPorts"; };
    tailnet-only-without-ts = {
      mod = { crewship.lockdown.firewall.sshOnTailnetOnly = true; };
      expect = "sshOnTailnetOnly requires profiles.tailscale";
    };
    sshd-port-not-in-firewall = {
      mod = { crewship.host.sshPorts = [ 22 ]; crewship.lockdown.sshd.ports = [ 2222 ]; };
      expect = "crewship.lockdown.sshd.ports";
    };
  };
  firewallBoundedCheck =
    if !invalidRejected then
      throw "expected all invalid firewall-ruleset.nix inputs to be rejected"
    else
      pkgs.runCommand "crewship-firewall-bounded-check" { } (''
        ${pkgs.python3}/bin/python3 ${./verify_firewall.py} ${boundedManifest}
      '' + lib.concatStringsSep "\n" (lib.mapAttrsToList (name: spec:
        let
          eval = evalHost spec.mod;
          failed = lib.filter (a: !a.assertion) eval.config.assertions;
          matched = lib.any (a: lib.hasInfix spec.expect a.message) failed;
        in
        if !matched then
          throw "expected ${name} to fail edge assertion matching '${spec.expect}'"
        else
          "echo 'ok: ${name} rejected'"
      ) badEdgeConfigs) + "\ntouch $out\n");
in
{
  inherit systemConfigs homeConfigurations;
  checks = {
    bad-host-assertions = badHostCheck;
    rust-ram-disk = rustRamDiskCheck;
    firewall-bounded-check = firewallBoundedCheck;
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
