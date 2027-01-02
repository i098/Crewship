# Golden roles: the system and home configs of two example hosts, and checks that:
# - each role's home generation, and the one with every agent-area profile, builds
# - native Nix agent-area units, every ExecStart/ExecStartPre store binary, the store paths each user unit names (all in
#   its own home's closure), moved unit text, private-skills setup, lockdown toggles, and Blaze XFS settings build and pass
#   verification in `agent-area`
# - a home switch that removes token suggestions stops their schedule first, or refuses with service management off
# - a home rollback to a generation without the unit step stops what the failed switch started
# - worker caps install root-owned launchers and both slices only when the opt-in is enabled
# These roles are test fixtures with fake release pins and facts: never a host's config, and never pushed to the cache.
{ pkgs, system-manager, home-manager }:
let
  lib = pkgs.lib;
  localPkgs = import ../pkgs/lib/local-pkgs.nix pkgs;
  roles = {
    # blueprint/config/default.yml as it is: an agent host.
    agent = { };
    # A fleet host: CI pool, iMessage and Signal bridges, crew board, desktop, browsers, guards, gateway, memory caps.
    fleet = {
      fleet.memory_caps.enabled = true;
      profiles = { docker = true; desktop = true; fleet_guards = true; fleet_browsers = true; gateway = true; };
      fleet.workspace_guard.enabled = true;
      runner_up.repos = [{ repo = "i098/crewship"; slots = 2; labels = [ "crewship" ]; }];
      imessage.owner = "+15550000000";
      board.github_sink = { repo = "i098/board"; issue = 7; };
      signal.account = "+15551234567";
    };
  };
  hostFacts = { processor_vcpus = 8; memtotal_mb = 16384; swaptotal_mb = 12287; distribution_release = "noble"; };
  hostWithFacts = facts: doc: {
    crewship = {
      config = doc;
      facts = facts;
    };
  };
  host = hostWithFacts hostFacts;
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
    bad-infinitary-account = { mod = { crewship.config.infinitary.account = "Bad Name"; }; expect = "crewship.config.infinitary.account"; };
    bad-memory-caps-ram = {
      mod = {
        crewship.config.fleet.memory_caps.enabled = true;
        crewship.facts = lib.mkForce {
          processor_vcpus = 8;
          memtotal_mb = 1800;
          swaptotal_mb = 0;
          distribution_release = "noble";
        };
      };
      expect = "memory_caps needs more than";
    };
    bad-memory-caps-swap = {
      mod = {
        crewship.config.fleet.memory_caps.enabled = true;
        crewship.facts = lib.mkForce {
          processor_vcpus = 8;
          memtotal_mb = 16384;
          distribution_release = "noble";
        };
      };
      expect = "swaptotal_mb";
    };
    bad-memory-caps-levels = {
      mod.crewship.config.fleet.memory_caps = { earlyoom_mib = 5120; earlyoom_kill_mib = 10240; };
      expect = "needs earlyoom_kill_mib (10240) <= earlyoom_mib (5120)";
    };
    bad-blaze-home = { mod = { crewship.blaze.home = "/root"; }; expect = "crewship.blaze.home"; };
    bad-blaze-uid = { mod = { crewship.blaze.uid = 0; }; expect = "crewship.blaze.uid"; };
    bad-imessage-cred-name = { mod = { crewship.imessage.credentialName = "../bad"; }; expect = "crewship.imessage.credentialName"; };
    bad-imessage-cred-file = { mod = { crewship.imessage.credentialFile = "/home/crew/../bad.cred"; }; expect = "crewship.imessage.credentialFile"; };
    bad-imessage-relay-multiline = { mod = { crewship.imessage.alertRelayCmd = "/bin/relay\nevil"; }; expect = "crewship.imessage.alertRelayCmd"; };
    bad-imessage-relay-blank = { mod = { crewship.imessage.alertRelayCmd = "   "; }; expect = "crewship.imessage.alertRelayCmd"; };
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
  # GNU coreutils sha256sum only in /run/system-manager/sw/bin beats bazelisk's
  # hash-only sha256sum (no file name, no stdin) and Ubuntu's uutils default
  # without replacing other coreutils such as timeout.
  gnuSha256sumCheck = pkgs.runCommand "crewship-gnu-sha256sum-check" { } ''
    set -euo pipefail
    fake="$TMPDIR/fake-bazelisk"
    sample="$TMPDIR/sample.txt"
    expected="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    mkdir -p "$fake"
    cat > "$fake/sha256sum" <<'EOF'
#!/bin/sh
if [ "$#" -ne 1 ]; then echo "Usage: $0 <file>" >&2; exit 1; fi
if [ "$1" = "--version" ]; then echo "open --version: no such file or directory" >&2; exit 1; fi
printf '%s\n' "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
EOF
    chmod +x "$fake/sha256sum"
    printf 'abc' > "$sample"
    orig_path=$PATH

    ${lib.concatMapStringsSep "\n" (role:
      let
        matches = lib.filter (p: (p.name or "") == "crewship-gnu-sha256sum")
          systemConfigs.${role}.config.environment.systemPackages;
        pkg =
          if lib.length matches != 1 then
            throw "expected exactly one crewship-gnu-sha256sum in ${role} systemPackages, got ${toString (lib.length matches)}"
          else
            lib.head matches;
      in
      ''
        # Only sha256sum is linked so timeout and other coreutils stay untouched.
        PATH="$orig_path"
        export PATH
        [ "$(ls -A '${pkg}/bin')" = "sha256sum" ]
        PATH='${pkg}/bin':"$fake":"$orig_path"
        export PATH
        [ "$(command -v sha256sum)" = '${pkg}/bin/sha256sum' ]
        # grep reads a captured string: under pipefail, grep -q closing a pipe early
        # kills sha256sum with SIGPIPE (exit 141) whenever it has not finished writing.
        grep -q 'GNU coreutils' <<<"$(sha256sum --version)"
        [ "$(sha256sum "$sample")" = "$expected  $sample" ]
        [ "$(printf 'abc' | sha256sum)" = "$expected  -" ]
      ''
    ) (lib.attrNames roles)}
    touch $out
  '';
  infinitaryUpdateRightCheck =
    let
      etc = systemConfigs.agent.config.environment.etc;
      rule = etc."sudoers.d/91-crew-infinitary-update";
      customCfg = system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { infinitary.account = "infworker"; })
        ];
      };
      customRule = customCfg.config.environment.etc."sudoers.d/91-infworker-infinitary-update";
      agentsOffCfg = system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { profiles.agents = false; })
        ];
      };
      sudoLink = "L+ /usr/local/bin/sudo - root root - /etc/crewship/infinitary-sudo";
      assertRule = cond: msg: if cond then true else throw "infinitary update right check failed: ${msg}";
      evalOk =
        assertRule (rule.mode == "0440") "default rule mode must be 0440"
        && assertRule (rule.replaceExisting == true) "default rule must replace an existing file"
        && assertRule (customRule.mode == "0440") "custom account rule missing"
        && assertRule (
          !(agentsOffCfg.config.environment.etc ? "sudoers.d/91-crew-infinitary-update")
        ) "agents off still emits the update right"
        && assertRule (lib.elem sudoLink systemConfigs.agent.config.systemd.tmpfiles.rules) "sudo link missing"
        && assertRule (
          !(lib.elem sudoLink agentsOffCfg.config.systemd.tmpfiles.rules)
        ) "agents off still links sudo";
    in
    assert evalOk;
    pkgs.runCommand "crewship-infinitary-update-right-check" { } ''
      rule='${rule.source}'
      custom_rule='${customRule.source}'
      grants() {
        updater=/opt/infinitary/resources/updater/infinitary-update
        printf '%s ALL=(root) NOPASSWD: %s' "$1" "$updater check, $updater stable *, $updater alpha *, $first_install *"
      }
      shim='${etc."crewship/infinitary-sudo".source}'
      first_install=$(sed -n 's/^first_install=//p' "$shim")
      [ -x "$shim" ] && [ -x "$first_install" ]
      [ "$(grep -v '^#' "$rule")" = "$(grants crew)" ]
      [ "$(grep -v '^#' "$custom_rule")" = "$(grants infworker)" ]
      for visudo in ${pkgs.sudo}/bin/visudo ${pkgs.sudo-rs}/bin/visudo; do
        "$visudo" -c -f "$custom_rule"
      done
      [ "$("$first_install" check; echo $?)" = 0 ]
      for refused in 1.2 1.2.3-beta.4 ../1.2.3 '1.2.3 -o x' '1.2.3;id'; do
        rc=0
        "$first_install" "$refused" || rc=$?
        [ "$rc" = 2 ]
      done
      grep -q '^# Crewship managed: Infinitary' "$rule"
      ${pkgs.jq}/bin/jq -e '.infinitary_account == "crew"' '${etc."crewship/verify.json".source}'
      ${pkgs.jq}/bin/jq -e '.update_rights_script | endswith("/libexec/update-rights/check.sh")' '${etc."crewship/verify.json".source}'
      touch $out
    '';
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
  tmpHardeningCheck =
    let
      agentUnits = systemConfigs.agent.config.environment.etc."systemd/system".source;
      agentVerify = systemConfigs.agent.config.environment.etc."crewship/verify.json".source;
      noAgentsCfg = system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { profiles.agents = false; })
        ];
      };
      noAgentsUnits = noAgentsCfg.config.environment.etc."systemd/system".source;
      noAgentsVerify = noAgentsCfg.config.environment.etc."crewship/verify.json".source;
      noMemoryCapsCfg = system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { profiles.agents = false; fleet.memory_caps.enabled = false; })
        ];
      };
      noMemoryCapsUnits = noMemoryCapsCfg.config.environment.etc."systemd/system".source;
      makeToggleCfg = attrs: system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { profiles.agents = false; })
          { crewship.lockdown.tmpMounts = attrs; }
        ];
      };
      toggleCases = [
        { name = "default-on"; attrs = { enable = true; }; expectTmp = true; expectVarTmp = true; expectSysctl = true; }
        { name = "default-off"; attrs = { enable = false; }; expectTmp = false; expectVarTmp = false; expectSysctl = false; }
        { name = "enable-false-tmp-true"; attrs = { enable = false; tmpEnable = true; }; expectTmp = true; expectVarTmp = false; expectSysctl = true; }
        { name = "enable-false-var-tmp-true"; attrs = { enable = false; varTmpEnable = true; }; expectTmp = false; expectVarTmp = true; expectSysctl = true; }
        { name = "enable-false-both-true"; attrs = { enable = false; tmpEnable = true; varTmpEnable = true; }; expectTmp = true; expectVarTmp = true; expectSysctl = true; }
        { name = "enable-true-tmp-false"; attrs = { enable = true; tmpEnable = false; }; expectTmp = false; expectVarTmp = true; expectSysctl = true; }
        { name = "enable-true-var-tmp-false"; attrs = { enable = true; varTmpEnable = false; }; expectTmp = true; expectVarTmp = false; expectSysctl = true; }
        { name = "enable-true-both-false"; attrs = { enable = true; tmpEnable = false; varTmpEnable = false; }; expectTmp = false; expectVarTmp = false; expectSysctl = true; }
      ];
      tmpOnlyCfg = makeToggleCfg { enable = false; tmpEnable = true; };
      tmpOnlyUnits = tmpOnlyCfg.config.environment.etc."systemd/system".source;
      tmpOnlyVerify = tmpOnlyCfg.config.environment.etc."crewship/verify.json".source;
      varTmpOnlyCfg = makeToggleCfg { enable = true; tmpEnable = false; };
      varTmpOnlyUnits = varTmpOnlyCfg.config.environment.etc."systemd/system".source;
      varTmpOnlyVerify = varTmpOnlyCfg.config.environment.etc."crewship/verify.json".source;
      invalidLimits = [ "32gb" "0g" "50%" "" "32" ];
      invalidLimitsRejected = lib.all (bad:
        !(builtins.tryEval (builtins.seq (makeToggleCfg { blockHardlimit = bad; }).outPath true)).success
      ) invalidLimits;
      validLimitCases = [
        { raw = "1024k"; upper = "1024K"; }
        { raw = "512m"; upper = "512M"; }
        { raw = "32g"; upper = "32G"; }
        { raw = "1t"; upper = "1T"; }
        { raw = "1024K"; upper = "1024K"; }
        { raw = "512M"; upper = "512M"; }
        { raw = "32G"; upper = "32G"; }
        { raw = "1T"; upper = "1T"; }
      ];
      validLimitUnits = map (vc: {
        inherit (vc) raw upper;
        units = (makeToggleCfg { blockHardlimit = vc.raw; }).config.environment.etc."systemd/system".source;
      }) validLimitCases;
      assertCheck = cond: msg: if cond then true else throw "tmp-hardening check failed: ${msg}";
      toggleOk = lib.all (tc:
        let
          c = (makeToggleCfg tc.attrs).config;
          hasTmp = c.systemd.units ? "tmp.mount";
          hasQuota = c.systemd.units ? "crewship-tmp-quota.service";
          hasVarTmp = c.systemd.units ? "var-tmp.mount";
          hasSysctl =
            let r = builtins.tryEval c.boot.kernel.sysctl."fs.suid_dumpable"; in
            r.success && r.value == 0;
        in
        assertCheck (hasTmp == tc.expectTmp) "${tc.name}: tmp.mount mismatch"
        && assertCheck (hasQuota == tc.expectTmp) "${tc.name}: crewship-tmp-quota.service mismatch"
        && assertCheck (hasVarTmp == tc.expectVarTmp) "${tc.name}: var-tmp.mount mismatch"
        && assertCheck (hasSysctl == tc.expectSysctl) "${tc.name}: fs.suid_dumpable mismatch"
      ) toggleCases;
      evalOk =
        assertCheck (systemConfigs.agent.config.crewship.lockdown.tmpMounts.tmpNoexec == false) "agents profile must keep /tmp executable"
        && assertCheck (systemConfigs.agent.config.systemd.units ? "tmp.mount") "agents profile missing tmp.mount"
        && assertCheck (lib.hasInfix "usrquota_block_hardlimit=32g" systemConfigs.agent.config.systemd.units."tmp.mount".text) "agents tmp.mount missing block hardlimit"
        && assertCheck (lib.hasInfix "X-StopOnRemoval=false" systemConfigs.agent.config.systemd.units."tmp.mount".text) "agents tmp.mount missing X-StopOnRemoval=false"
        && assertCheck (systemConfigs.agent.config.systemd.units ? "var-tmp.mount") "agents profile missing var-tmp.mount"
        && assertCheck (noAgentsCfg.config.crewship.lockdown.tmpMounts.tmpNoexec == true) "non-agents profile must set tmpNoexec"
        && assertCheck (noAgentsCfg.config.systemd.units ? "tmp.mount") "non-agents profile missing tmp.mount"
        && assertCheck (noAgentsCfg.config.systemd.units ? "var-tmp.mount") "non-agents profile missing var-tmp.mount"
        && assertCheck (noAgentsCfg.config.boot.kernel.sysctl."fs.suid_dumpable" == 0) "fs.suid_dumpable must be 0"
        && assertCheck (lib.hasInfix "size=50%%" noMemoryCapsCfg.config.systemd.units."tmp.mount".text) "memory_caps off must escape size=50%%"
        && assertCheck invalidLimitsRejected "invalid blockHardlimit values must be rejected"
        && toggleOk;
    in
    assert evalOk;
    pkgs.runCommand "crewship-tmp-hardening-check" { } ''
      tmp_agent='${agentUnits}/tmp.mount'
      test -e "$tmp_agent"
      grep -q 'What=tmpfs' "$tmp_agent"
      grep -q 'Where=/tmp' "$tmp_agent"
      grep -q 'Type=tmpfs' "$tmp_agent"
      grep -q 'Options=mode=1777,strictatime,nosuid,nodev,size=2129M,nr_inodes=1m,x-systemd.graceful-option=usrquota,x-systemd.graceful-option=usrquota_block_hardlimit=32g' "$tmp_agent"
      grep -q '^X-StopOnRemoval=false$' "$tmp_agent"
      test -L '${agentUnits}/local-fs.target.wants/tmp.mount'
      test -L '${agentUnits}/system-manager.target.wants/tmp.mount'
      dropin_agent='${agentUnits}/user-runtime-dir@.service.d/60-crewship-tmp-quota.conf'
      test -e "$dropin_agent"
      grep -q '^ExecStartPost=-/nix/store/.*-crewship-tmp-quota %i$' "$dropin_agent"
      quota_script=$(sed -n 's/^ExecStartPost=-\([^ ]*\) %i$/\1/p' "$dropin_agent")
      test -x "$quota_script"
      grep -q 'setquota -u "\$uid" 32G 32G 0 0 /tmp' "$quota_script"
      grep -q 'usrquota' "$quota_script"
      quota_svc='${agentUnits}/crewship-tmp-quota.service'
      test -e "$quota_svc"
      grep -q '^After=tmp.mount$' "$quota_svc"
      grep -q "^ExecStart=$quota_script --active$" "$quota_svc"
      grep -q '^WantedBy=multi-user.target system-manager.target$' "$quota_svc"
      ! grep -q '^RemainAfterExit=true$' "$quota_svc"
      test -L '${agentUnits}/system-manager.target.wants/crewship-tmp-quota.service'
      var_tmp='${agentUnits}/var-tmp.mount'
      test -e "$var_tmp"
      grep -q 'What=/var/tmp' "$var_tmp"
      grep -q 'Where=/var/tmp' "$var_tmp"
      grep -q 'Type=none' "$var_tmp"
      grep -q 'Options=bind,nosuid,nodev,noexec' "$var_tmp"
      test -L '${agentUnits}/local-fs.target.wants/var-tmp.mount'
      test -L '${agentUnits}/system-manager.target.wants/var-tmp.mount'
      ${pkgs.jq}/bin/jq -e '.lockdown_tmp_mounts == true and .lockdown_tmp_mount == true and .lockdown_var_tmp_mount == true and .lockdown_tmp_noexec == false and .lockdown_var_tmp_noexec == true' '${agentVerify}'

      tmp='${noAgentsUnits}/tmp.mount'
      test -e "$tmp"
      grep -q 'What=tmpfs' "$tmp"
      grep -q 'Where=/tmp' "$tmp"
      grep -q 'Type=tmpfs' "$tmp"
      grep -q 'Options=mode=1777,strictatime,nosuid,nodev,noexec,size=2129M,nr_inodes=1m,x-systemd.graceful-option=usrquota,x-systemd.graceful-option=usrquota_block_hardlimit=32g' "$tmp"
      grep -q 'ConditionPathIsSymbolicLink=!/tmp' "$tmp"
      grep -q 'DefaultDependencies=false' "$tmp"
      grep -q '^X-StopOnRemoval=false$' "$tmp"
      test -L '${noAgentsUnits}/local-fs.target.wants/tmp.mount'
      test -L '${noAgentsUnits}/system-manager.target.wants/tmp.mount'
      test -e '${noAgentsUnits}/user-runtime-dir@.service.d/60-crewship-tmp-quota.conf'
      grep -q 'Options=bind,nosuid,nodev,noexec' '${noAgentsUnits}/var-tmp.mount'
      ${pkgs.jq}/bin/jq -e '.lockdown_tmp_mounts == true and .lockdown_tmp_mount == true and .lockdown_var_tmp_mount == true and .lockdown_tmp_noexec == true and .lockdown_var_tmp_noexec == true' '${noAgentsVerify}'

      grep -q 'size=50%%,' '${noMemoryCapsUnits}/tmp.mount'
      ! grep -q 'size=50%,' '${noMemoryCapsUnits}/tmp.mount'

      test -e '${tmpOnlyUnits}/tmp.mount'
      test -e '${tmpOnlyUnits}/user-runtime-dir@.service.d/60-crewship-tmp-quota.conf'
      test -e '${tmpOnlyUnits}/crewship-tmp-quota.service'
      test ! -e '${tmpOnlyUnits}/var-tmp.mount'
      ${pkgs.jq}/bin/jq -e '.lockdown_tmp_mounts == false and .lockdown_tmp_mount == true and .lockdown_var_tmp_mount == false' '${tmpOnlyVerify}'

      test ! -e '${varTmpOnlyUnits}/tmp.mount'
      test ! -e '${varTmpOnlyUnits}/user-runtime-dir@.service.d/60-crewship-tmp-quota.conf'
      test ! -e '${varTmpOnlyUnits}/crewship-tmp-quota.service'
      test -e '${varTmpOnlyUnits}/var-tmp.mount'
      ${pkgs.jq}/bin/jq -e '.lockdown_tmp_mounts == true and .lockdown_tmp_mount == false and .lockdown_var_tmp_mount == true' '${varTmpOnlyVerify}'

      ${lib.concatMapStringsSep "\n" (vc: ''
        vc_quota=$(sed -n 's/^ExecStartPost=-\([^ ]*\) %i$/\1/p' '${vc.units}/user-runtime-dir@.service.d/60-crewship-tmp-quota.conf')
        grep -q 'setquota -u "\$uid" ${vc.upper} ${vc.upper} 0 0 /tmp' "$vc_quota"
        grep -q 'usrquota_block_hardlimit=${vc.raw}' '${vc.units}/tmp.mount'
      '') validLimitUnits}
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
        # Rule: crewship-firewall-release allows in UFW each SSH port of every ruleset the generator writes,
        # from where that ruleset allows SSH. UFW's saved rules here name no port.
        printf '#!/bin/sh\ncase "$1" in status) echo "Status: active" ;; allow) shift; echo "$*" | sed "s/ comment .*//" >> allowed ;; esac\n' > ufw
        printf '#!/bin/sh\n' > ok
        chmod +x ufw ok
        ${lib.concatMapStringsSep "\n" (c: ''
          cp ${c.file} accepted.nft
          : > allowed
          CREWSHIP_FIREWALL_ACCEPTED=$PWD/accepted.nft CREWSHIP_UFW_BIN=$PWD/ufw CREWSHIP_UFW_INIT=$PWD/ok \
            CREWSHIP_NFT_BIN=$PWD/ok CREWSHIP_SSHD_BIN= CREWSHIP_LOCKDOWN_SYSCTL=/nonexistent \
            sh ${../../blueprint/maintenance/crewship-firewall-release}
          [ "$(cat allowed)" = "${lib.concatMapStringsSep "\n" (p: if c.sshOnTailnetOnly then "in on tailscale0 to any port ${toString p} proto tcp" else "${toString p}/tcp") (lib.sort (a: b: a < b) (lib.unique c.sshPorts))}" ] \
            || { echo "release allowed '$(cat allowed)' for ${c.file}" >&2; exit 1; }
        '') boundedValidCases}
        echo "ok: release allowed the SSH ports of ${toString (lib.length boundedValidCases)} generated rulesets"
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
  # Verify native Nix /etc files, user units, sibling-grouped scripts, and host config wiring.
  igHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      ../home/crew.nix
      (host { workspace = "/srv/work"; mac_ssh = { host = "100.64.0.2"; user = "op"; dia_cookies = true; }; })
      { crewship.vars.crewship_instagram_dm_operator = "123456"; }
    ];
  };
  imessageCardsHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      ../home/crew.nix
      (host (roles.fleet // {
        imessage = roles.fleet.imessage // { cards = { url = "https://cards.example.com"; }; };
      }))
    ];
  };
  spacedGuardHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ ../home/crew.nix (host (roles.fleet // { workspace = "/srv/my 50% work"; })) ];
  };
  guardEnvQuotedCheck =
    let
      files = spacedGuardHome.config.home.file;
      lines = lib.concatMap (name: lib.splitString "\n" files.".config/systemd/user/crewship-${name}.service".text)
        [ "docker-guard" "storage-guard" "pressure-guard" ];
      env = builtins.filter (lib.hasPrefix "Environment=") lines;
      unquoted = builtins.filter (l: lib.hasInfix " " l && !(lib.hasPrefix ''Environment="'' l)) env;
    in
    if unquoted == [ ] && builtins.elem ''Environment="FM_HOME=/srv/my 50%% work/firstmate"'' env
    then pkgs.runCommand "crewship-guard-env-quoted" { } "touch $out"
    else throw "guard units split a value at a space: ${lib.concatStringsSep "; " unquoted}";
  fleetEtc = systemConfigs.fleet.config.environment.etc;
  agentEtc = systemConfigs.agent.config.environment.etc;
  fleetHomeFiles = homeConfigurations.fleet.config.home-files;
  agentHomeFiles = homeConfigurations.agent.config.home-files;
  igHomeFiles = igHome.config.home-files;
  rexPackages = lib.filter (p: (p.pname or p.name or "") == "rex")
    homeConfigurations.agent.config.home.packages;
  # nix/home/tools.nix: the commands in ~/.local/bin are the pinned packages (CREW-16 found omp missing,
  # so the omp-as-pi preflight failed on a fresh Nix host). This runs that preflight on the agent home's own links,
  # with no other omp on PATH, and runs the gh guard through its link.
  toolsOnPathCheck = pkgs.runCommand "crewship-tools-on-path" { } ''
    bin=${agentHomeFiles}/.local/bin
    for cmd in omp node npm npx bun bunx uv uvx gh gh-axi no-mistakes treehouse gws rtk nvim sentrux fallow tla tla-ts pyrefly tuios btop-bin blaze-bin acpx backpass; do
      test -x "$bin/$cmd" || { echo "agent home has no ~/.local/bin/$cmd" >&2; exit 1; }
    done
    test ! -e ${noServicesHome.config.home-files}/.local/bin/sgrep
    export HOME=$TMPDIR/home
    mkdir -p "$HOME"
    OMP_AS_PI_REFUSALS=$TMPDIR/refusals.log PATH="$bin:${pkgs.coreutils}/bin:${pkgs.gnugrep}/bin" ${agentHomeFiles}/.no-mistakes/omp-as-pi/omp-as-pi --omp-as-pi-check
    [ "$(PATH="$bin:${pkgs.coreutils}/bin" "$bin/gh" --version | head -n 1 | cut -d' ' -f1-2)" = "gh version" ]
    test -f ${agentHomeFiles}/.sentrux/plugins/python/grammars/${if pkgs.stdenv.hostPlatform.isAarch64 then "linux-aarch64" else "linux-x86_64"}.so
    test -f ${agentHomeFiles}/.sentrux/plugins/vlang/grammars/${if pkgs.stdenv.hostPlatform.isAarch64 then "linux-aarch64" else "linux-x86_64"}.so
    touch $out
  '';
  rexPkg = if rexPackages == [ ] then throw "agent home does not install the pinned rex package" else lib.head rexPackages;
  noServicesHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ ../home/crew.nix (host { start_services = false; }) ];
  };
  # manageUserUnits (nix/home/crew.nix) starts rex.socket from its sockets.target.wants link when services are on and
  # makes no systemd call with start_services false; tests/test_nix_agent_area_rules.py runs it. The files stay staged.
  rexActivationCheck =
    pkgs.runCommand "crewship-rex-activation-check" { } ''
      test -e ${noServicesHome.config.home-files}/.config/systemd/user/rex.socket
      test -e ${noServicesHome.config.home-files}/.config/systemd/user/rex.service
      test -L ${noServicesHome.config.home-files}/.config/systemd/user/sockets.target.wants/rex.socket
      touch $out
    '';
  rexConfiguredHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      ../home/crew.nix
      (host {
        start_services = false;
        rex = { channel = "stable"; tailnet = true; tailnet_hostname = "build-rex"; };
      })
    ];
  };
  # crewship.rex adds bounded restarts, the optional tailnet listener and rex-fleet,
  # while the default home keeps its base rex.service and has no rex-fleet.
  rexConfiguredCheck =
    pkgs.runCommand "crewship-rex-configured-check" { } ''
      set -eu
      test ! -e ${noServicesHome.config.home-files}/.local/bin/rex-fleet
      ! grep -q '^StartLimit' ${noServicesHome.config.home-files}/.config/systemd/user/rex.service
      rex_service=${rexConfiguredHome.config.home-files}/.config/systemd/user/rex.service
      grep -q '^StartLimitIntervalSec=900$' "$rex_service"
      grep -q '^StartLimitBurst=5$' "$rex_service"
      grep -q '^OOMScoreAdjust=0$' "$rex_service"
      grep -q '^Environment=GODEBUG=$' "$rex_service"
      grep -q '^ExecStart=${rexPkg}/bin/rex server run --log-format text --tailscale --tailscale-hostname build-rex$' "$rex_service"
      test -x ${rexConfiguredHome.config.home-files}/.local/bin/rex-fleet
      mkdir bin
      cat > bin/rex <<'EOF'
      #!/bin/sh
      printf '%s\n' "$*" >> "$PWD/calls"
      exit 0
      EOF
      chmod +x bin/rex
      PATH="$PWD/bin:$PATH" ${pkgs.bash}/bin/bash ${rexConfiguredHome.config.home-files}/.local/bin/rex-fleet > fleet.out
      grep -q '^session fleet ready$' fleet.out
      grep -q '^new fleet --window workers -- herdr session attach default$' calls
      grep -q '/home/crew/Dev/firstmate' calls
      touch $out
    '';
  # Every golden home, and one with services off, meets the host contract fleet repositories read (nix/host-contract.nix).
  hostContract = import ../host-contract.nix { inherit lib; };
  hostContractCheck =
    let
      homes = homeConfigurations // { no-services = noServicesHome; rex-configured = rexConfiguredHome; };
      problems = lib.concatLists (lib.mapAttrsToList
        (name: h: map (p: "${name}: ${p}") (hostContract.problems h.config)) homes);
    in
    assert problems == [ ] || throw "Crewship host contract broken: ${lib.concatStringsSep "; " problems}";
    pkgs.runCommand "crewship-host-contract" { } "touch $out";
  expectedFleetUnits = [
    "crewship-dev-server-reaper.service" "crewship-dev-server-reaper.timer"
    "crewship-devtools-bridge-reaper.service" "crewship-devtools-bridge-reaper.timer"
    "crewship-docker-guard.service" "crewship-docker-guard.timer"
    "crewship-gateway.service" "crewship-novnc.service"
    "crewship-pressure-guard.service" "crewship-pressure-guard.timer"
    "crewship-storage-guard.service" "crewship-storage-guard.timer"
    "crewship-tunnel.service" "crewship-vnc.service"
    "fm-workspace-guard.service"
    "fleet-browser-chrome.service" "fleet-browser-gc.service" "fleet-browser-gc.timer"
    "fleet-browser-obscura.service" "fleet-browser-sync.service" "fleet-browser-sync.timer"
    "fleet-browser-voxl.service" "fm-imessage-check.service" "fm-imessage-check.timer"
    "fm-imessage-heal@.service" "fm-imessage.service" "fm-imessage@.service" "fm-signal.service"
    "default.target.wants/crewship-gateway.service" "default.target.wants/crewship-novnc.service"
    "default.target.wants/crewship-tunnel.service" "default.target.wants/crewship-vnc.service"
    "default.target.wants/fm-workspace-guard.service"
    "default.target.wants/fleet-browser-obscura.service" "default.target.wants/fleet-browser-voxl.service"
    "default.target.wants/fm-imessage.service" "default.target.wants/fm-signal.service"
    "timers.target.wants/crewship-dev-server-reaper.timer" "timers.target.wants/crewship-devtools-bridge-reaper.timer"
    "timers.target.wants/crewship-docker-guard.timer" "timers.target.wants/crewship-pressure-guard.timer"
    "timers.target.wants/crewship-storage-guard.timer" "timers.target.wants/fleet-browser-gc.timer"
    "timers.target.wants/fleet-browser-sync.timer" "timers.target.wants/fm-imessage-check.timer"
  ];
  nativeUnitsCheck = pkgs.runCommand "crewship-native-units-check" { } ''
    set -eu
    # 1. Native /etc files exist with expected content.
    test -f ${agentEtc."nftables.d/crewship-firewall.nft".source}
    test -f ${agentEtc."ssh/sshd_config.d/00-crewship-hardening.conf".source}
    grep -q '^PasswordAuthentication no$' ${agentEtc."ssh/sshd_config.d/00-crewship-hardening.conf".source}
    grep -q '^PermitRootLogin no$' ${agentEtc."ssh/sshd_config.d/00-crewship-hardening.conf".source}
    # On Ubuntu 24.04 ssh.socket starts before ssh.service, which is what creates /run/sshd; sshd -t fails
    # without it, so the sshd reload unit must create it like crewship-firewall.service does.
    grep -q '^ExecStartPre=.*/mkdir -p -m 0755 /run/sshd$' ${agentEtc."systemd/system".source}/crewship-sshd-reload.service
    test -f ${fleetEtc."default/google-chrome".source}
    test -f ${fleetEtc."systemd/journald.conf.d/50-fleet-ratelimit.conf".source}

    # 2. All ported fleet user units and .wants links exist on fleet and are absent on agent.
    for u in ${lib.concatMapStringsSep " " lib.escapeShellArg expectedFleetUnits}; do
      test -L "${fleetHomeFiles}/.config/systemd/user/$u" -o -e "${fleetHomeFiles}/.config/systemd/user/$u"
      test ! -L "${agentHomeFiles}/.config/systemd/user/$u" -a ! -e "${agentHomeFiles}/.config/systemd/user/$u"
    done

    # 3. Content invariants on native units: real CI image names, workspace FM_HOME, Chrome/Xvfb, AppArmor.
    grep -q 'RUNNER_UP_IMAGE=crewship-ci-runner:latest' "${fleetHomeFiles}/.config/systemd/user/crewship-storage-guard.service"
    grep -q 'RUNNER_UP_DIND_IMAGE=crewship-ci-runner-dind:latest' "${fleetHomeFiles}/.config/systemd/user/crewship-storage-guard.service"
    grep -q 'RUNNER_UP_IMAGE=crewship-ci-runner:latest' "${fleetHomeFiles}/.config/systemd/user/crewship-pressure-guard.service"
    grep -q 'FM_HOME=/home/crew/Dev/firstmate' "${fleetHomeFiles}/.config/systemd/user/crewship-storage-guard.service"
    grep -q 'FLEET_CHROME_BIN=' "${fleetHomeFiles}/.config/systemd/user/fleet-browser-voxl.service"
    grep -q 'ConditionPathExists=.*/Xvfb' "${fleetHomeFiles}/.config/systemd/user/fleet-browser-voxl.service"
    test -f ${fleetEtc."apparmor.d/crewship-nix-chromium".source}
    apparmor_bin=$(${pkgs.gawk}/bin/awk '$1 == "profile" && $2 == "crewship-nix-chromium" { print $3; exit }' ${fleetEtc."apparmor.d/crewship-nix-chromium".source})
    test -n "$apparmor_bin"
    test -x "$apparmor_bin"

    # 4. Sibling-grouped realpaths and real import resolution for Bun and Python entries.
    bun_bin="${(let ca = pkgs.callPackage ../pkgs/ca-bundle.nix { }; callPkg = lib.callPackageWith (pkgs // { ca-bundle = ca; callPackage = callPkg; }); in callPkg ../pkgs/bun.nix { })}/bin/bun"
    [ "$(dirname "$(readlink -f "${fleetHomeFiles}/.local/bin/imessage-deploy.ts")")" = "$(dirname "$(readlink -f "${fleetHomeFiles}/.local/bin/ownership.ts")")" ]
    [ "$(dirname "$(readlink -f "${fleetHomeFiles}/.local/bin/fm-claim")")" = "$(dirname "$(readlink -f "${fleetHomeFiles}/.local/bin/desk-claim.ts")")" ]
    test -e "${fleetHomeFiles}/.local/share/crewship/imessage/stage/bridge.ts"
    test ! -e "${fleetHomeFiles}/.local/share/crewship/imessage/stage/node_modules"
    test -e "${fleetHomeFiles}/.local/share/crewship/imessage/node_modules"
    "$bun_bin" build --target=bun --outdir="$TMPDIR/bun-deploy" "$(readlink -f "${fleetHomeFiles}/.local/bin/imessage-deploy.ts")" >/dev/null
    "$bun_bin" build --target=bun --outdir="$TMPDIR/bun-selfheal" "$(readlink -f "${fleetHomeFiles}/.local/bin/imessage-selfheal.ts")" >/dev/null
    "$bun_bin" build --target=bun --outdir="$TMPDIR/bun-claim" "$(readlink -f "${fleetHomeFiles}/.local/bin/desk-claim.ts")" >/dev/null
    "$bun_bin" build --target=bun --external=spectrum-ts --external=tz-lookup --outdir="$TMPDIR/bun-bridge" "$(readlink -f "${fleetHomeFiles}/.local/share/crewship/imessage/stage/bridge.ts")" >/dev/null

    # 5. Legacy crewship_instagram_dm_operator var enables Instagram units, custom workspace, and sibling imports.
    test -f "${igHomeFiles}/.config/systemd/user/instagram-desk.service"
    ! grep -q '^Persistent=' "${igHomeFiles}/.config/systemd/user/dia-cookies.timer" || exit 1
    grep -q '^OnCalendar=\*:0/5$' "${igHomeFiles}/.config/systemd/user/instagram-dm-poll.timer"
    ! grep -Eq '^On(Boot|UnitActive)Sec=' "${igHomeFiles}/.config/systemd/user/instagram-dm-poll.timer" || exit 1
    [ "$(grep '^Environment=INSTAGRAM_DM_DIR=' "${igHomeFiles}/.config/systemd/user/instagram-dm-poll.service")" = "$(grep '^Environment=INSTAGRAM_DM_DIR=' "${igHomeFiles}/.config/systemd/user/instagram-dm-listen.service")" ]
    grep -q 'FM_HOME=/srv/work/firstmate' "${igHomeFiles}/.config/systemd/user/instagram-desk.service"
    test -f "${igHomeFiles}/.local/share/crewship/instagram-desk/desk-deadline.ts"
    "$bun_bin" build --target=bun --outdir="$TMPDIR/bun-ig" "$(readlink -f "${igHomeFiles}/.local/share/crewship/instagram-desk/instagram-desk.ts")" >/dev/null
    [ "$(dirname "$(readlink -f "${igHomeFiles}/.local/bin/reel_curator.py")")" = "$(dirname "$(readlink -f "${igHomeFiles}/.local/bin/instagram_dm.py")")" ]
    PYTHONPYCACHEPREFIX="$TMPDIR/pycache" ${pkgs.python3}/bin/python3 - "$(readlink -f "${igHomeFiles}/.local/bin/reel_curator.py")" <<'PY'
import ast, pathlib, sys
curator = pathlib.Path(sys.argv[1])
sibling_dir = curator.parent
tree = ast.parse(curator.read_text(encoding="utf-8"), filename=str(curator))
assert (sibling_dir / "instagram_dm.py").is_file(), "missing sibling instagram_dm.py beside reel_curator.py"
PY
    PYTHONPYCACHEPREFIX="$TMPDIR/pycache" ${pkgs.python3}/bin/python3 -m py_compile "$(readlink -f "${igHomeFiles}/.local/bin/instagram_dm.py")" "$(readlink -f "${igHomeFiles}/.local/bin/reel_curator.py")"

    # 6. Bug: apport's start sets fs.suid_dumpable to 2, so after a reboot of an Ubuntu host with apport, crewship-verify
    #    failed and every pull rolled back. crewship-sysctl must start after apport and restart when apport restarts.
    sysctl_unit=${agentEtc."systemd/system".source}/crewship-sysctl.service
    grep -Eq '^After=(.* )?apport\.service( |$)' "$sysctl_unit"
    grep -Eq '^PartOf=(.* )?apport\.service( |$)' "$sysctl_unit"

    # 7. The pinned rex package and its socket unit are in the Nix home, so a fresh host passes verify.
    rex_socket=${agentHomeFiles}/.config/systemd/user/rex.socket
    rex_service=${agentHomeFiles}/.config/systemd/user/rex.service
    test -x ${rexPkg}/bin/rex
    grep -q '^ListenStream=%t/rex/server.sock$' "$rex_socket"
    grep -q '^SocketMode=0600$' "$rex_socket"
    grep -q '^WantedBy=sockets.target$' "$rex_socket"
    grep -q '^Type=notify$' "$rex_service"
    grep -q '^ExecStart=${rexPkg}/bin/rex server run --log-format text$' "$rex_service"
    grep -q '^Delegate=yes$' "$rex_service"
    grep -q '^DelegateSubgroup=server$' "$rex_service"
    grep -q '^Environment=REX_CGROUP_DELEGATED=1$' "$rex_service"
    test -L '${agentHomeFiles}/.config/systemd/user/sockets.target.wants/rex.socket'
    test -e '${fleetHomeFiles}/.config/systemd/user/rex.socket'
    test -L '${fleetHomeFiles}/.config/systemd/user/sockets.target.wants/rex.socket'
    touch $out
  '';
  workspaceGuardCheck =
    let
      fleetRules = systemConfigs.fleet.config.systemd.tmpfiles.rules;
      agentRules = systemConfigs.agent.config.systemd.tmpfiles.rules;
      hasRule = rules: lib.any (r: lib.hasPrefix "L+ /usr/local/bin/fm-workspace-guard - root root - " r) rules;
    in
    if hasRule fleetRules && !(hasRule agentRules) then
      pkgs.runCommand "crewship-workspace-guard-check" { } ''
        test -x ${../../blueprint/fleet/host/fm-workspace-guard}
        grep -q '^ExecStart=/usr/local/bin/fm-workspace-guard watch$' '${fleetHomeFiles}/.config/systemd/user/fm-workspace-guard.service'
        grep -q '^Restart=always$' '${fleetHomeFiles}/.config/systemd/user/fm-workspace-guard.service'
        grep -q '^Nice=19$' '${fleetHomeFiles}/.config/systemd/user/fm-workspace-guard.service'
        grep -q '^MemoryMax=256M$' '${fleetHomeFiles}/.config/systemd/user/fm-workspace-guard.service'
        test -L '${fleetHomeFiles}/.config/systemd/user/default.target.wants/fm-workspace-guard.service'
        test ! -e '${agentHomeFiles}/.config/systemd/user/fm-workspace-guard.service'
        touch $out
      ''
    else throw "workspace-guard check failed: /usr/local/bin/fm-workspace-guard tmpfiles rule must match the enabled setting";
  # Fixtures for lockdown toggle grid, Blaze XFS, and all optional agent-area features.
  mkSystem = doc: extra: system-manager.lib.makeSystemConfig {
    modules = [ ../system/base.nix (host doc) extra ];
  };
  lockdownOffSystem = mkSystem { } {
    crewship.lockdown.agentUser.enable = false;
    crewship.lockdown.packageGuards.enable = false;
  };
  # runner_up needs the docker profile and a repository (nix/system/ci-lib.nix).
  blazeDoc = {
    profiles.docker = true;
    runner_up = {
      build_gate = true;
      blaze_xfs_mount = "/mnt/blaze-xfs";
      repos = [ { repo = "i098/crewship"; slots = 1; labels = [ "crewship" ]; } ];
    };
  };
  blazeXfsSystem = mkSystem blazeDoc { };
  blazeCleanUnitNames = [ "crewship-blaze-xfs-clean.service" "crewship-blaze-xfs-clean.timer" ];
  blazeUnitNames = [ "blaze-pinned.service" ] ++ blazeCleanUnitNames;
  # With start_services false a switch starts nothing (CONTRIBUTING.md); system-manager starts what system-manager.target
  # wants, restarts every changed unit it lists unless the unit opts out and stops every unit it no longer lists.
  offlineBlazeSystem = mkSystem (blazeDoc // { start_services = false; }) { };
  offlineAgentHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ ../home/crew.nix (host { start_services = false; }) ];
  };

  # Sampled check grid for Rule 2 (4 evaluated Nix host configs: agent account never in privileged groups).
  agentPrivilegeGrid = [
    (mkSystem { } { crewship.lockdown.agentUser.enable = true; crewship.lockdown.packageGuards.enable = true; }).config
    (mkSystem { } { crewship.lockdown.agentUser.enable = true; crewship.lockdown.packageGuards.enable = false; }).config
    (mkSystem { profiles.docker = true; } { crewship.lockdown.agentUser.enable = true; crewship.lockdown.packageGuards.enable = true; }).config
    (mkSystem { profiles.docker = true; profiles.desktop = true; profiles.fleet_guards = true; } { crewship.lockdown.agentUser.enable = true; }).config
  ];

  allAgentHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      ../home/crew.nix
      (host {
        data_dir = "/srv/data";
        profiles = {
          agents = true;
          firstmate = true;
          development = true;
          chat = true;
          project_databases = true;
          public_skills = true;
          agent_instructions = true;
          docker = true;
        };
        skills = {
          private_source = "/tmp/crewship-private-skills-fixture";
        };
        usage = {
          endpoint = "https://usage.example.invalid/v1/traces";
          mount = "/srv/data";
        };
        token_suggestions = {
          enabled = true;
          fm_home = "/home/crew/Dev/firstmate";
        };
        gh_replies = {
          account = "octocat";
        };
        github_board = {
          repo = "i098/crewship";
          project = 42;
        };
        board = {
          github_sink = {
            repo = "i098/board";
            issue = 7;
          };
        };
        inherit (blazeDoc) runner_up;
      })
    ];
  };

  # Fixture with public_skills enabled and no private_source: home.file holds no public skill, and
  # crewship-skills-setup runs with the public set only.
  publicSkillsHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      ../home/crew.nix
      (host {
        profiles = {
          agents = true;
          public_skills = true;
        };
      })
    ];
  };

  memoryCapsLib = import ../system/memory-caps-lib.nix { inherit lib; };
  memoryCapsFacts = { processor_vcpus = 8; memtotal_mb = 23459; swaptotal_mb = 12287; distribution_release = "noble"; };
  memoryCapsSystem = system-manager.lib.makeSystemConfig {
    modules = [ ../system/base.nix (hostWithFacts memoryCapsFacts { fleet.memory_caps.enabled = true; }) ];
  };
  memoryCapsLevelsSystem = system-manager.lib.makeSystemConfig {
    modules = [
      ../system/base.nix
      (hostWithFacts { processor_vcpus = 8; memtotal_mb = 253206; swaptotal_mb = 0; distribution_release = "noble"; } {
        fleet.memory_caps = { enabled = true; earlyoom_mib = 10240; earlyoom_kill_mib = 5120; alert_mib = 25600; shm_max_mib = 0; };
      })
    ];
  };
  memoryCapsSmallSystem = system-manager.lib.makeSystemConfig {
    modules = [
      ../system/base.nix
      (hostWithFacts { processor_vcpus = 8; memtotal_mb = 3900; swaptotal_mb = 0; distribution_release = "noble"; } {
        fleet.memory_caps.enabled = true;
      })
    ];
  };
  memoryCapsHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ ../home/crew.nix (hostWithFacts memoryCapsFacts { fleet.memory_caps.enabled = true; }) ];
  };
  memoryCapsSmallHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      ../home/crew.nix
      (hostWithFacts { processor_vcpus = 8; memtotal_mb = 3900; swaptotal_mb = 0; distribution_release = "noble"; } {
        fleet.memory_caps.enabled = true;
      })
    ];
  };
  memoryCapsDisabledSystem = system-manager.lib.makeSystemConfig {
    modules = [ ../system/base.nix (hostWithFacts memoryCapsFacts { fleet.memory_caps.enabled = false; }) ];
  };
  memoryCapsDisabledHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ ../home/crew.nix (hostWithFacts memoryCapsFacts { fleet.memory_caps.enabled = false; }) ];
  };
  memoryCapsHomeCheckData = pkgs.writeText "memory-caps-home-check" memoryCapsHome.config.home.activation.checkRexMemoryCap.data;
  memoryCapsHomeApplyData = pkgs.writeText "memory-caps-home-apply" memoryCapsHome.config.home.activation.applyRexMemoryCaps.data;
  memoryCapsParityCheck =
    let
      steps = lib.genList (i: i - 2) 5;
      spread = lib.genList (i: 512 + i * i * 911) 40;
      sizes = lib.concatMap (kink: map (step: kink + step) steps) [ 2048 3938 12800 25600 252062 ] ++ spread;
      expected = map (memtotal_mb:
        let c = memoryCapsLib.compute { inherit memtotal_mb; swaptotal_mb = 0; };
        in "${toString memtotal_mb} " + (if c.enoughRam
          then "reserve=${toString c.reserveMiB} user_max=${toString c.userMaxMiB} tmpfs_max=${toString c.tmpfsMaxMiB} early_margin=${toString c.earlyoomMarginMiB} alert_margin=${toString c.alertMarginMiB}"
          else "too-little")) sizes;
    in
    pkgs.runCommand "crewship-memory-caps-parity" { } ''
      mkdir -p root/proc
      echo 'tmpfs /tmp tmpfs rw 0 0' > root/proc/mounts
      while read -r size want; do
        printf 'MemTotal: %s kB\nSwapTotal: 0 kB\n' "$((size * 1024))" > root/proc/meminfo
        if CREWSHIP_MEMORY_GUARD_SYSTEMCTL=true bash -x ${../../blueprint}/maintenance/crewship-memory-guard-install \
          --root "$PWD/root" --user crew --dry-run > log 2>&1; then
          got=$(for name in reserve user_max tmpfs_max early_margin alert_margin; do
            sed -nE "s/^\++ ($name=[0-9]+)\$/\1/p" log | tail -1
          done | paste -sd' ')
        elif grep -q 'too little' log; then
          got=too-little
        else
          cat log >&2; exit 1
        fi
        [ "$got" = "$want" ] || { echo "$size MiB: Nix gives '$want', the installer gives '$got'" >&2; exit 1; }
      done < ${pkgs.writeText "memory-caps-expected" (lib.concatMapStrings (line: line + "\n") expected)}
      touch $out
    '';
  # A host's levels reach the guard unchanged, an unset level keeps the size from RAM, and only a
  # forced stop at or below the stop level, itself below RAM, is accepted (CREW-307's card).
  memoryCapsLevelsCheck =
    let
      fields = {
        earlyoom_mib = "earlyoomTriggerMiB";
        earlyoom_kill_mib = "earlyoomKillMiB";
        alert_mib = "alertAvailMiB";
        tmpfs_max_mib = "tmpfsMaxMiB";
        shm_max_mib = "shmMaxMiB";
      };
      values = { earlyoom_mib = 1111; earlyoom_kill_mib = 999; alert_mib = 2222; tmpfs_max_mib = 777; shm_max_mib = 0; };
      subsets = lib.foldl' (sets: name: sets ++ map (set: set // { ${name} = values.${name}; }) sets) [ { } ] (builtins.attrNames fields);
      keepsOthers = memtotal_mb: levels:
        let
          facts = { inherit memtotal_mb; swaptotal_mb = 0; };
          base = memoryCapsLib.compute facts;
          follows = lib.optionalAttrs (levels ? tmpfs_max_mib && !(levels ? shm_max_mib)) { shmMaxMiB = levels.tmpfs_max_mib; };
          set = lib.mapAttrs' (name: value: lib.nameValuePair fields.${name} value) levels;
        in
        memoryCapsLib.compute (facts // { inherit levels; }) == base // follows // set;
      ram = 16384;
      points = [ 1 5119 5120 5121 10240 16383 16384 16385 ];
      orderCases = lib.concatMap (stop: map (kill: { inherit stop kill; }) points) points;
      orderOk = { stop, kill }:
        memoryCapsLib.levelsOk (memoryCapsLib.compute {
          memtotal_mb = ram;
          swaptotal_mb = 0;
          levels = { earlyoom_mib = stop; earlyoom_kill_mib = kill; };
        }) == (kill <= stop && stop < ram);
      bad = lib.concatMap (size: map (levels: "${toString size} ${builtins.toJSON levels}")
          (builtins.filter (levels: !(keepsOthers size levels)) subsets)) [ 3900 23459 253206 ]
        ++ map (c: "stop ${toString c.stop} kill ${toString c.kill}") (builtins.filter (c: !(orderOk c)) orderCases);
    in
    if bad == [ ]
    then pkgs.runCommand "crewship-memory-caps-levels" { } "touch $out"
    else throw "memory-caps levels check failed: ${lib.concatStringsSep "; " bad}";
  memoryCapsCheck =
    let
      enabled = memoryCapsSystem.config;
      small = memoryCapsSmallSystem.config;
      disabled = memoryCapsDisabledSystem.config;
      enabledUnits = enabled.build.etc.staticEnv;
      smallUnits = small.build.etc.staticEnv;
      disabledUnits = disabled.build.etc.staticEnv;
      homeFiles = memoryCapsHome.config.home.file;
      homeCheck = homeFiles.".config/systemd/user/rex.service.d/60-crewship-limits.conf".text;
      homeMemory = homeFiles.".config/systemd/user/rex.service.d/61-crewship-memory.conf".text;
      smallHomeMemory = memoryCapsSmallHome.config.home.file.".config/systemd/user/rex.service.d/61-crewship-memory.conf".text;
      guardEnv = enabled.systemd.services.crewship-memory-guard.environment;
      timerCfg = enabled.systemd.timers.crewship-memory-guard.timerConfig;
      earlyExec = enabled.systemd.services.crewship-earlyoom.serviceConfig.ExecStart;
      userInfinitaryTxt = enabled.environment.etc."systemd/user/app.slice.d/60-crewship-memory.conf".text;
      userInfinitaryServiceTxt = enabled.environment.etc."systemd/user/infinitary.service.d/60-crewship-memory.conf".text;
      assertCaps = cond: msg: if cond then true else throw "memory-caps check failed: ${msg}";
      agentHost = memoryCapsLib.compute { memtotal_mb = 257558; swaptotal_mb = 0; };
      levelled = memoryCapsLevelsSystem.config;
      levelledEnv = levelled.systemd.services.crewship-memory-guard.environment;
      levelledTmp = (lib.findFirst (m: m.where == "/tmp") null levelled.systemd.mounts).options;
      evalOk =
        assertCaps (lib.any (p: (p.name or "") == "crewship-memory-caps-units") enabled.systemd.packages) "enabled system config lacks memory-caps units package"
        && assertCaps (!(lib.any (p: (p.name or "") == "crewship-memory-caps-units") disabled.systemd.packages)) "disabled system config emits memory-caps units package"
        && assertCaps (enabled.systemd.services ? crewship-memory-caps) "enabled system config lacks crewship-memory-caps service"
        && assertCaps (!(disabled.systemd.services ? crewship-memory-caps)) "disabled system config emits crewship-memory-caps service"
        && assertCaps (enabled.system-manager.preActivationAssertions ? crewshipMemoryCaps) "enabled system config lacks pre-activation use check"
        && assertCaps (!(disabled.system-manager.preActivationAssertions ? crewshipMemoryCaps)) "disabled system config emits pre-activation use check"
        && assertCaps (enabled.systemd.services ? crewship-memory-guard) "enabled system config lacks crewship-memory-guard service"
        && assertCaps (enabled.systemd.timers ? crewship-memory-guard) "enabled system config lacks crewship-memory-guard timer"
        && assertCaps (!(disabled.systemd.services ? crewship-memory-guard)) "disabled system config emits crewship-memory-guard service"
        && assertCaps (!(disabled.systemd.timers ? crewship-memory-guard)) "disabled system config emits crewship-memory-guard timer"
        && assertCaps (guardEnv.MEMORY_TMPFS_MAX_MIB == "3049") "guard tmpfs cap is not the computed tmpfs cap"
        && assertCaps (guardEnv.MEMORY_SHM_MAX_MIB == "3049") "default /dev/shm cap is not the tmpfs cap"
        && assertCaps (lib.hasInfix "-M 10485760,5242880" levelled.systemd.services.crewship-earlyoom.serviceConfig.ExecStart) "host levels do not reach earlyoom"
        && assertCaps (levelledEnv.MEMORY_ALERT_AVAIL_MIB == "25600") "host alert level does not reach the guard"
        && assertCaps (levelledEnv.MEMORY_SHM_MAX_MIB == "0") "host without a /dev/shm limit still has one"
        && assertCaps (levelledEnv.MEMORY_LIMIT_MIB == "232950") "host levels changed the user.slice cap"
        && assertCaps (lib.hasInfix "size=32768M" levelledTmp) "host levels changed the /tmp cap"
        && assertCaps (agentHost.userMaxMiB == 236954) "270 GB host user.slice cap is not RAM minus 8 percent"
        && assertCaps (agentHost.tmpfsMaxMiB == 32768) "270 GB host tmpfs cap is not 32 GiB"
        && assertCaps (agentHost.earlyoomTriggerMiB == 25755) "270 GB host earlyoom trigger is not reserve plus 2 percent"
        && assertCaps (agentHost.alertAvailMiB == 41208) "270 GB host alert threshold is not reserve plus 8 percent"
        && assertCaps (agentHost.systemMinMiB + agentHost.sshMinMiB + agentHost.tailscaleMinMiB + agentHost.infinitaryMinMiB <= agentHost.reserveMiB) "protected minimums exceed the host reserve"
        && assertCaps (guardEnv.MEMORY_ALERT_AVAIL_MIB == "3752") "guard alert threshold is not reserve plus reserve"
        && assertCaps (guardEnv.MEMORY_SYSTEM_MIN_MIB == "1024") "guard system reserve is not set"
        && assertCaps (guardEnv.MEMORY_SSH_MIN_MIB == "256") "guard ssh reserve is not set"
        && assertCaps (guardEnv.MEMORY_TAILSCALE_MIN_MIB == "512") "guard tailscale reserve is not set"
        && assertCaps (guardEnv.MEMORY_INFINITARY_MIN_MIB == "512") "guard infinitary reserve is not set"
        && assertCaps (timerCfg.OnUnitActiveSec == "5s") "guard timer interval is not 5s"
        && assertCaps (lib.hasInfix "earlyoom" earlyExec) "earlyoom service does not run earlyoom"
        && assertCaps (lib.hasInfix "-M 2445312,1921024" earlyExec) "earlyoom thresholds are not 10 percent above reserve and reserve"
        && assertCaps (lib.hasInfix "-s 100,100" earlyExec) "earlyoom swap thresholds can postpone a stop"
        && assertCaps (lib.hasInfix "--ignore" earlyExec) "earlyoom service does not keep protected processes"
        && assertCaps (enabled.systemd.services ? crewship-earlyoom) "enabled system config lacks crewship-earlyoom service"
        && assertCaps (!(disabled.systemd.services ? crewship-earlyoom)) "disabled system config emits crewship-earlyoom service"
        && assertCaps (lib.hasInfix "MemoryMin=512M" userInfinitaryTxt) "infinitary app slice lacks MemoryMin"
        && assertCaps (lib.hasInfix "OOMScoreAdjust=-900" userInfinitaryServiceTxt) "infinitary service lacks OOMScoreAdjust"
        && assertCaps (memoryCapsHome.config.home.activation ? checkRexMemoryCap) "enabled home config lacks rex use check"
        && assertCaps (memoryCapsHome.config.home.activation ? applyRexMemoryCaps) "enabled home config lacks rex runtime cap apply"
        && assertCaps (!(memoryCapsDisabledHome.config.home.activation ? checkRexMemoryCap)) "disabled home config emits rex use check"
        && assertCaps (!(memoryCapsDisabledHome.config.home.activation ? applyRexMemoryCaps)) "disabled home config emits rex runtime cap apply"
        && assertCaps (lib.hasInfix "StartLimitIntervalSec=900" homeCheck) "rex limits drop-in lacks StartLimitIntervalSec"
        && assertCaps (lib.hasInfix "StartLimitBurst=5" homeCheck) "rex limits drop-in lacks StartLimitBurst"
        && assertCaps (lib.hasInfix "OOMPolicy=continue" homeCheck) "rex limits drop-in lacks OOMPolicy"
        && assertCaps (lib.hasInfix "TasksMax=8192" homeCheck) "rex limits drop-in lacks TasksMax"
        && assertCaps (lib.hasInfix "MemoryMax=19424M" homeMemory) "rex memory drop-in lacks MemoryMax"
        && assertCaps (lib.hasInfix "MemorySwapMax=11058M" homeMemory) "rex memory drop-in lacks MemorySwapMax"
        && assertCaps (lib.hasInfix "MemoryMax=2588M" smallHomeMemory) "small host rex memory drop-in lacks MemoryMax"
        && assertCaps (lib.hasInfix "MemorySwapMax=0M" smallHomeMemory) "small host rex memory drop-in lacks zero swap cap"
        && assertCaps (!(memoryCapsDisabledHome.config.home.file ? ".config/systemd/user/rex.service.d/61-crewship-memory.conf")) "disabled home config emits rex memory drop-in";
    in
    assert evalOk;
    pkgs.runCommand "crewship-memory-caps-check" { } ''
      set -eu
      # System drop-ins are sized from MemTotal/SwapTotal; disabled config has none.
      test -f '${enabledUnits}/systemd/system/user.slice.d/60-crewship-memory.conf'
      grep -q '^MemoryMax=21583M$' '${enabledUnits}/systemd/system/user.slice.d/60-crewship-memory.conf'
      test -f '${enabledUnits}/systemd/system/system.slice.d/60-crewship-memory.conf'
      grep -q '^MemoryMin=1024M$' '${enabledUnits}/systemd/system/system.slice.d/60-crewship-memory.conf'
      for dir in crew-recovery-ssh.service ssh.service sshd.service; do
        grep -q '^MemoryMin=256M$' '${enabledUnits}'/systemd/system/$dir.d/60-crewship-memory.conf
        grep -q '^OOMScoreAdjust=-900$' '${enabledUnits}'/systemd/system/$dir.d/60-crewship-memory.conf
      done
      for dir in tailmux.service tailscaled.service crewship-tailscaled.service; do
        grep -q '^MemoryMin=512M$' '${enabledUnits}'/systemd/system/$dir.d/60-crewship-memory.conf
        grep -q '^OOMScoreAdjust=-900$' '${enabledUnits}'/systemd/system/$dir.d/60-crewship-memory.conf
      done
      grep -q '^MemoryMin=512M$' '${enabledUnits}/systemd/system/infinitary.service.d/60-crewship-memory.conf'
      grep -q '^OOMScoreAdjust=-900$' '${enabledUnits}/systemd/system/infinitary.service.d/60-crewship-memory.conf'
      test -f '${enabledUnits}/systemd/user/app.slice.d/60-crewship-memory.conf'
      test -f '${enabledUnits}/systemd/user/infinitary.service.d/60-crewship-memory.conf'
      test ! -e '${disabledUnits}/systemd/system/user.slice.d/60-crewship-memory.conf'
      test ! -e '${disabledUnits}/systemd/system/system.slice.d/60-crewship-memory.conf'
      test ! -e '${disabledUnits}/systemd/system/crew-recovery-ssh.service.d/60-crewship-memory.conf'
      grep -q '^MemoryMax=2876M$' '${smallUnits}/systemd/system/user.slice.d/60-crewship-memory.conf'
      grep -q '^MemoryMin=1024M$' '${smallUnits}/systemd/system/system.slice.d/60-crewship-memory.conf'

      # Fake systemctl for the system and user apply/check scripts.
      mkdir -p bin runtime
      cat > bin/systemctl <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$SCTL_LOG"
case " $* " in
  *" is-active "*) exit "''${STUB_ACTIVE:-0}" ;;
  *" show "*)
    prop=""
    while [ $# -gt 0 ]; do
      case "$1" in
        -p) prop=$2; shift 2 ;;
        --value) shift ;;
        show) shift ;;
        --user) shift ;;
        *) shift ;;
      esac
    done
    case "$prop" in
      MemoryCurrent) printf '%s\n' "''${STUB_CURRENT:-0}" ;;
      MemoryMax) printf '%s\n' "''${STUB_MEMORY_MAX:-infinity}" ;;
      MemorySwapMax) printf '%s\n' "''${STUB_MEMORY_SWAP_MAX:-infinity}" ;;
      MemoryMin|MemoryLow) printf '%s\n' "''${STUB_MEMORY_MIN:-0}" ;;
      TasksMax) printf '%s\n' "''${STUB_TASKS_MAX:-infinity}" ;;
    esac
    ;;
esac
exit 0
EOF
      chmod +x bin/systemctl
      export SCTL_LOG="$PWD/calls" XDG_RUNTIME_DIR="$PWD/runtime"
      ${pkgs.python3}/bin/python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$XDG_RUNTIME_DIR/bus"

      # System pre-activation check refuses when the account uses at or above its cap.
      check='${enabled.system-manager.preActivationAssertions.crewshipMemoryCaps.script}'
      apply='${enabled.systemd.services.crewship-memory-caps.serviceConfig.ExecStart}'
      if STUB_CURRENT=$((21584 * 1048576)) CREWSHIP_MEMORY_CAPS_SYSTEMCTL=$PWD/bin/systemctl "$check" 2> err; then
        echo "system memory-cap check accepted use at the cap" >&2
        exit 1
      fi
      grep -q 'user.slice uses 21584 MiB, at or above its 21583 MiB cap' err
      STUB_CURRENT=$((20480 * 1048576)) CREWSHIP_MEMORY_CAPS_SYSTEMCTL=$PWD/bin/systemctl "$check"

      # System runtime apply sets changed properties and stays quiet when they already match.
      : > "$SCTL_LOG"
      STUB_ACTIVE=0 STUB_CURRENT=$((1024 * 1048576)) CREWSHIP_MEMORY_CAPS_SYSTEMCTL=$PWD/bin/systemctl "$apply"
      grep -qx -- 'set-property --runtime user.slice MemoryMax=21583M' "$SCTL_LOG"
      grep -qx -- 'set-property --runtime system.slice MemoryMin=1024M' "$SCTL_LOG"
      : > "$SCTL_LOG"
      STUB_ACTIVE=0 STUB_CURRENT=$((1024 * 1048576)) STUB_MEMORY_MAX=$((21583 * 1048576)) STUB_MEMORY_MIN=$((1024 * 1048576))         CREWSHIP_MEMORY_CAPS_SYSTEMCTL=$PWD/bin/systemctl "$apply"
      if grep -q 'set-property' "$SCTL_LOG"; then
        echo "system memory-cap apply changed matching properties" >&2
        exit 1
      fi
      : > "$SCTL_LOG"
      STUB_ACTIVE=0 STUB_CURRENT=$((21584 * 1048576)) CREWSHIP_MEMORY_CAPS_SYSTEMCTL=$PWD/bin/systemctl "$apply" 2> err
      grep -q 'user.slice uses 21584 MiB, at or above its 21583 MiB cap' err
      if grep -q 'user.slice MemoryMax' "$SCTL_LOG"; then
        echo "system memory-cap apply set a cap below current use" >&2
        exit 1
      fi

      # Home rex check and runtime apply use the user manager and never restart rex.service.
      home_check=$(grep -o '/nix/store/[^ ]*-crewship-rex-memory-cap-check' ${memoryCapsHomeCheckData} | head -n 1)
      home_apply=$(grep -o '/nix/store/[^ ]*-crewship-rex-memory-caps-apply' ${memoryCapsHomeApplyData} | head -n 1)
      test -x "$home_check" -a -x "$home_apply"
      if STUB_CURRENT=$((19425 * 1048576)) CREWSHIP_MEMORY_CAPS_USER_SYSTEMCTL=$PWD/bin/systemctl "$home_check" 2> err; then
        echo "rex memory-cap check accepted use at the cap" >&2
        exit 1
      fi
      grep -q 'uses 19425 MiB, at or above its 19424 MiB cap' err
      STUB_CURRENT=$((1024 * 1048576)) CREWSHIP_MEMORY_CAPS_USER_SYSTEMCTL=$PWD/bin/systemctl "$home_check"
      : > "$SCTL_LOG"
      STUB_CURRENT=$((1024 * 1048576)) STUB_ACTIVE=0 CREWSHIP_MEMORY_CAPS_USER_SYSTEMCTL=$PWD/bin/systemctl "$home_apply"
      grep -qx -- '--user set-property --runtime rex.service MemoryMax=19424M MemorySwapMax=11058M' "$SCTL_LOG"
      grep -qx -- '--user set-property --runtime rex.service TasksMax=8192' "$SCTL_LOG"
      if grep -q 'restart' "$SCTL_LOG"; then
        echo "rex memory-cap apply restarted rex.service" >&2
        exit 1
      fi
      : > "$SCTL_LOG"
      STUB_CURRENT=$((1024 * 1048576)) STUB_ACTIVE=0 STUB_MEMORY_MAX=$((19424 * 1048576)) \
        STUB_MEMORY_SWAP_MAX=$((11058 * 1048576)) STUB_TASKS_MAX=8192 \
        CREWSHIP_MEMORY_CAPS_USER_SYSTEMCTL=$PWD/bin/systemctl "$home_apply"
      if grep -q 'set-property' "$SCTL_LOG"; then
        echo "rex memory-cap apply changed matching properties" >&2
        exit 1
      fi
      : > "$SCTL_LOG"
      STUB_CURRENT=$((19425 * 1048576)) STUB_ACTIVE=0 CREWSHIP_MEMORY_CAPS_USER_SYSTEMCTL=$PWD/bin/systemctl "$home_apply" 2> err
      grep -q 'uses 19425 MiB, at or above its 19424 MiB cap' err
      if grep -q 'set-property --runtime rex.service MemoryMax' "$SCTL_LOG"; then
        echo "rex memory-cap apply set a cap below current use" >&2
        exit 1
      fi
      touch $out
    '';

  agentSys = systemConfigs.agent.config;
  offSys = lockdownOffSystem.config;
  blazeSys = blazeXfsSystem.config;
  offlineBlazeSys = offlineBlazeSystem.config;
  agentHome = homeConfigurations.agent.config;
  fleetHome = homeConfigurations.fleet.config;
  allHome = allAgentHome.config;
  pubSkillsHome = publicSkillsHome.config;

  privilegedGroups = [ "sudo" "admin" "wheel" "docker" "lxd" ];
  assertTrue = cond: msg: if cond then true else throw "agent-area-check failed: ${msg}";

  # Rule 2 check across every evaluated system config in the option grid: neither users.users.agent.extraGroups
  # nor any users.groups.<privileged>.members grants root/container privilege to `agent`.
  agentUnprivilegedChecks = map (sys:
    let
      uGroups = sys.users.users.agent.extraGroups or [ ];
      gMembers = lib.flatten (map (g: (sys.users.groups.${g}.members or [ ])) privilegedGroups);
    in
    assertTrue (lib.all (g: !(lib.elem g privilegedGroups)) uGroups && !(lib.elem "agent" gMembers))
      "agent account must never be in any privileged group (sudo, admin, wheel, docker, lxd)"
  ) agentPrivilegeGrid;

  agentAreaAssertions = agentUnprivilegedChecks ++ [
    # The iMessage slot unit reads the Photon secret from an encrypted systemd credential, and the other units
    # take their credentials from the service environment, not ~/super.env.
    (let
      slotUnit = fleetHome.home.file.".config/systemd/user/fm-imessage@.service".text;
      cardsUnit = imessageCardsHome.config.home.file.".config/systemd/user/fm-cards-tunnel.service".text;
      signalUnit = fleetHome.home.file.".config/systemd/user/fm-signal.service".text;
      frontUnit = fleetHome.home.file.".config/systemd/user/fm-imessage.service".text;
    in
      assertTrue (!(lib.hasInfix "super.env" slotUnit) && !(lib.hasInfix "set -a" slotUnit) && lib.hasInfix "/bin/bun bridge.ts" slotUnit)
        "fm-imessage@.service must run the bridge from the service environment without sourcing ~/super.env"
      && assertTrue (lib.hasInfix "LoadCredentialEncrypted=photon-project-secret:/home/crew/.config/credstore.encrypted/photon-project-secret.cred" slotUnit)
        "fm-imessage@.service must load the encrypted Photon project secret credential"
      && assertTrue (!(lib.hasInfix "PHOTON_PROJECT_SECRET" slotUnit) && !(lib.hasInfix "PHOTON_PROJECT_SECRET" frontUnit))
        "Photon project secret must not appear in the iMessage unit environment"
      && assertTrue (!(lib.hasInfix "FM_IMESSAGE_ALERT_RELAY_CMD" slotUnit) && !(lib.hasInfix "FM_IMESSAGE_SEND" homeConfigurations.fleet.config.home.activation.manageUserUnits.data))
        "default iMessage units must leave FM_IMESSAGE_ALERT_RELAY_CMD unset for drop-ins and omit FM_IMESSAGE_SEND"
      && assertTrue (!(lib.hasInfix "super.env" cardsUnit) && !(lib.hasInfix "set -a" cardsUnit) && lib.hasInfix "TUNNEL_TOKEN=" cardsUnit)
        "fm-cards-tunnel.service must read its token from the service environment without sourcing ~/super.env"
      && assertTrue (!(lib.hasInfix "super.env" signalUnit) && lib.hasInfix "--secrets-file /home/crew/.config/crewship-signal.env" signalUnit)
        "fm-signal.service must not default its secrets file to ~/super.env"
      && assertTrue (lib.hasInfix "ConditionPathExists=%S/fm-imessage/active" frontUnit)
        "fm-imessage.service must skip when no active slot is recorded"
    )
    # Isolated agent user: home /srv/agent, 0700 work dir, sandbox wrapper
    (assertTrue (agentSys.users.users ? agent) "agent user missing")
    (assertTrue (agentSys.users.users.agent.home == "/srv/agent") "agent home must be /srv/agent")
    (assertTrue (lib.elem "d /srv/agent/work 0700 agent agent -" agentSys.systemd.tmpfiles.rules) "agent work dir tmpfile missing")
    (assertTrue (lib.any (p: (p.name or "") == "crewship-agent-session") agentSys.environment.systemPackages) "crewship-agent-session wrapper missing")
    # Agent-scoped package guards: no host-wide /etc/uv/uv.toml; agent-only npmrc and uv.toml
    (assertTrue (!(agentSys.environment.etc ? "uv/uv.toml")) "uv.toml must not be host-wide in /etc/uv/uv.toml")
    (assertTrue (lib.hasInfix ''exclude-newer = "3 days"'' agentSys.environment.etc."crewship/agent-uv.toml".text) "agent-uv.toml missing exclude-newer")
    (assertTrue (lib.hasInfix "ignore-scripts=true" agentSys.environment.etc."crewship/agent-npmrc".text) "agent-npmrc missing ignore-scripts=true")
    (assertTrue (lib.hasInfix "min-release-age=3" agentSys.environment.etc."crewship/agent-npmrc".text) "agent-npmrc missing min-release-age=3")
    (assertTrue (lib.elem "L+ /srv/agent/.npmrc - agent agent - /etc/crewship/agent-npmrc" agentSys.systemd.tmpfiles.rules) "/srv/agent/.npmrc tmpfile link missing")
    (assertTrue (lib.elem "L+ /srv/agent/.config/uv/uv.toml - agent agent - /etc/crewship/agent-uv.toml" agentSys.systemd.tmpfiles.rules) "/srv/agent/.config/uv/uv.toml tmpfile link missing")
    # Lockdown toggles off: omitted cleanly
    (assertTrue (!(offSys.users.users ? agent)) "agent user must be omitted when lockdown.agentUser.enable = false")
    (assertTrue (!(offSys.environment.etc ? "crewship/agent-uv.toml")) "agent-uv.toml must be omitted when lockdown.packageGuards.enable = false")
    (assertTrue (!(offSys.environment.etc ? "crewship/agent-npmrc")) "agent-npmrc must be omitted when lockdown.packageGuards.enable = false")
    # Rule 3 + Blaze XFS: bin/blaze-bin, restartIfChanged = false, parent tmpfiles owned by user, guarded cargo config
    (assertTrue (blazeSys.systemd.services ? blaze-pinned) "blaze-pinned.service missing")
    (assertTrue (blazeSys.systemd.services.blaze-pinned.restartIfChanged == false) "blaze-pinned must set restartIfChanged = false")
    (assertTrue (lib.hasInfix "/bin/blaze-bin toolchain" blazeSys.systemd.services.blaze-pinned.serviceConfig.ExecStartPre) "blaze-pinned must install its toolchain in ExecStartPre")
    (assertTrue (blazeSys.systemd.services.blaze-pinned.serviceConfig.ExecStartPre == "${lib.removeSuffix " serve --memory-gb 24" blazeSys.systemd.services.blaze-pinned.serviceConfig.ExecStart} toolchain") "blaze-pinned ExecStartPre must use the same blaze-bin")
    (assertTrue (blazeSys.systemd.services.blaze-pinned.serviceConfig.TimeoutStartSec == 300) "blaze-pinned must set TimeoutStartSec = 300 for first-start toolchain download")
    (assertTrue (lib.hasInfix "/bin/blaze-bin serve --memory-gb 24" blazeSys.systemd.services.blaze-pinned.serviceConfig.ExecStart) "blaze-pinned must run bin/blaze-bin serve")
    (assertTrue (lib.elem "d /home/crew/.cargo 0755 crew crew -" blazeSys.systemd.tmpfiles.rules) "blaze tmpfiles must own ~/.cargo parent")
    (assertTrue (lib.elem "d /home/crew/.local/share/crewship/tools 0755 crew crew -" blazeSys.systemd.tmpfiles.rules) "blaze tmpfiles must own ~/.local/share/crewship/tools parent")
    # systemd-tmpfiles keeps the first line for a path and drops the rest, so a Blaze line for a home folder would
    # replace base.nix's line that keeps the person's mode.
    (let
      typeAndPath = map (rule: lib.concatStringsSep " " (lib.take 2 (lib.splitString " " rule))) blazeSys.systemd.tmpfiles.rules;
      repeated = lib.filter (key: lib.count (k: k == key) typeAndPath > 1) (lib.unique typeAndPath);
    in assertTrue (repeated == [ ]) "a tmpfiles path has two lines of the same type: ${toString repeated}")
    (assertTrue (!(blazeSys.systemd.services ? crewship-blaze-xfs-cargo-config)) "duplicate system-level blaze cargo unit must not exist")
    (assertTrue (allHome.systemd.user.services.crewship-blaze-xfs-cargo-config.Unit.ConditionPathExists == [ "/home/crew/.cargo/config.toml" "!/home/crew/.local/share/crewship/tools/blaze/cargo-home/config.toml" ]) "blaze user cargo ConditionPathExists must require source and absent dest")
    (assertTrue (lib.elem "seedCargoConfig" allHome.home.activation.manageUserUnits.after) "manageUserUnits must run after seedCargoConfig, or a fresh Blaze host gets no cargo config")
    (assertTrue (blazeSys.systemd.timers ? crewship-blaze-xfs-clean) "crewship-blaze-xfs-clean.timer missing")
    (assertTrue (lib.all (n: blazeSys.build.services ? ${n}) blazeUnitNames
      && lib.all (n: !(offlineBlazeSys.build.services ? ${n})) blazeCleanUnitNames)
      "with start_services false system-manager must list no Blaze clean-up unit, or a switch starts or restarts it")
    (let
      blazeRamUnitNames = [
        "run-infinitary\\x2dblaze\\x2dram.mount"
        "infinitary-blaze-ram-xfs.service"
        "infinitary-blaze-seed.service"
        "infinitary-blaze-prune.service"
        "infinitary-blaze-prune.timer"
      ];
    in assertTrue (lib.all (n: blazeSys.build.services ? ${n}) blazeRamUnitNames
      && lib.all (n: !(offlineBlazeSys.build.services ? ${n})) blazeRamUnitNames)
      "with start_services false system-manager must list no Blaze RAM unit, or a switch restarts it")
    (assertTrue (offlineBlazeSys.build.services ? "blaze-pinned.service")
      "with start_services false system-manager must keep listing blaze-pinned, or a switch from start_services true stops a running build")
    (assertTrue (offlineBlazeSys.system-manager.preActivationAssertions.crewshipBlazeXfsMount.enable)
      "the Blaze XFS mount check must still refuse a switch with start_services false")
    (assertTrue (blazeSys.system-manager.preActivationAssertions.crewshipBlazeIoUring.enable
      && offlineBlazeSys.system-manager.preActivationAssertions.crewshipBlazeIoUring.enable)
      "the Blaze io_uring check must refuse incompatible kernels with start_services true or false")
    (let
      managedCall = data: lib.any (lib.hasSuffix "-crewship-manage-user-units") (lib.splitString "\n" data);
    in assertTrue (managedCall allHome.home.activation.manageUserUnits.data
      && !(managedCall offlineAgentHome.config.home.activation.manageUserUnits.data)
      && lib.hasInfix " --record-only" offlineAgentHome.config.home.activation.manageUserUnits.data)
      "with start_services true the home switch must manage user units, and with false only keep its record of them")
    (assertTrue (offlineAgentHome.config.home.activation.reloadSystemd.data == "") "with start_services false the home switch must make no systemd reload")
    # Found by the offline-switch live scenario: edge.nix stopped the gateway units on a start_services false switch.
    (assertTrue (homeConfigurations.agent.config.home.activation ? crewshipGatewayStop && !(offlineAgentHome.config.home.activation ? crewshipGatewayStop))
      "with start_services false the home switch must not stop the gateway units")
    (let
      offlineFleet = home-manager.lib.homeManagerConfiguration {
        inherit pkgs;
        modules = [ ../home/crew.nix (host (roles.fleet // { start_services = false; })) ];
      };
    in assertTrue (homeConfigurations.fleet.config.home.activation ? stopLegacyCiUserUnits
      && !(offlineFleet.config.home.activation ? stopLegacyCiUserUnits))
      "with start_services false the home switch must not stop the legacy CI user units")
    # Ordering & semantics on setup units
    (assertTrue (lib.elem "crewship-seed-no-mistakes-config.service" allHome.systemd.user.services.crewship-no-mistakes-agent-setup.Unit.Wants) "no-mistakes-agent-setup must Want seed unit")
    (assertTrue (lib.elem "crewship-firstmate-checkout.service" allHome.systemd.user.services.crewship-gh-replies-register.Unit.Wants) "gh-replies-register must Want firstmate-checkout")
    (assertTrue (lib.elem "crewship-firstmate-checkout.service" allHome.systemd.user.services.crewship-firstmate-config-setup.Unit.Wants) "firstmate-config-setup must Want firstmate-checkout")
    # The first manual report runs before any completed cycle exists, so only the schedule waits on --check-cycle.
    (let
      report = allHome.systemd.user.services.crewship-token-suggestions;
      check = allHome.systemd.user.services.crewship-token-suggestions-check;
      timer = allHome.systemd.user.timers.crewship-token-suggestions;
    in assertTrue (
      !(report.Service ? ExecStartPre)
      && check.Service.ExecStart == map (cmd: "${cmd} --check-cycle") report.Service.ExecStart
      && check.Service.RemainAfterExit
      && check.Install.WantedBy == [ "default.target" ]
      && lib.elem ''{"fm_home":"/home/crew/Dev/firstmate","snapshots":[]}'' check.Unit.X-Restart-Triggers
      && (timer.Unit.Requires or [ ]) == [ "crewship-token-suggestions-check.service" ]
      && (timer.Unit.After or [ ]) == [ "crewship-token-suggestions-check.service" ]
    ) "token-suggestions: the report must run ungated, and the timer must require a --check-cycle unit that reruns on new inputs")
    (assertTrue ((allHome.systemd.user.services.crewship-token-suggestions-check.Unit.DefaultDependencies or true) == false)
      "token-suggestions-check must set DefaultDependencies=false, or it forms an ordering cycle with its timer")
    (assertTrue (!(allHome.systemd.user.services.crewship-skills-setup.Service ? RemainAfterExit)) "skills-setup must not set RemainAfterExit so every switch refreshes skills")
    (assertTrue (!(allHome.home.file ? ".omp/agent/skills/break-it")) "public skills must not be in home.file (skills.py owns them uniformly)")
    (assertTrue (!(pubSkillsHome.home.file ? ".omp/agent/skills/break-it")) "public skills must not be in home.file even without private_source")
    (assertTrue (allHome.home.file.".local/bin/rex".force == true) ".local/bin/rex must set force = true to replace pre-Nix symlinks")
    (assertTrue (!(allHome.home.file ? ".local/bin/rex-fleet")) "rex-fleet is opt-in with crewship.rex")
    (assertTrue (rexConfiguredHome.config.home.file ? ".local/bin/rex-fleet") "crewship.rex must install rex-fleet")
    (assertTrue (allHome.home.file.".local/share/crewship/compact-adviser/current".force == true) "compact-adviser/current must set force = true to replace pre-Nix symlinks")
    # #1738: no firstmate/state/* symlink in home.file
    (assertTrue (!(lib.any (k: lib.hasInfix "firstmate/state/" k) (lib.attrNames allHome.home.file))) "firstmate/state/* must not be in home.file")
  ];

  agentSessionPkgOf = sys: lib.findFirst (p: (p.name or "") == "crewship-agent-session")
    (throw "crewship-agent-session missing") sys.environment.systemPackages;
  agentSessionPkg = agentSessionPkgOf agentSys;
  agentProxySessionPkg = agentSessionPkgOf
    (mkSystem { } { crewship.lockdown.agentUser.hostWebProxy = true; }).config;
  idmapSys = (mkSystem { profiles.firstmate = true; } {
    crewship.lockdown.agentUser.firstmateIdmap = true;
  }).config;
  idmapNoProjectsSys = (mkSystem { profiles.firstmate = true; } {
    crewship.lockdown.agentUser.firstmateIdmap = true;
    crewship.lockdown.agentUser.shareProjects = false;
  }).config;
  offlineIdmapSys = (mkSystem { profiles.firstmate = true; start_services = false; } {
    crewship.lockdown.agentUser.firstmateIdmap = true;
  }).config;
  idmapSessionPkg = agentSessionPkgOf idmapSys;
  idmapNoProjectsSessionPkg = agentSessionPkgOf idmapNoProjectsSys;
  idmapNoAgentSys = (mkSystem { profiles.firstmate = true; } {
    crewship.lockdown.agentUser.enable = false;
    crewship.lockdown.agentUser.firstmateIdmap = true;
  }).config;
  idmapNoFirstmateSys = (mkSystem { profiles.firstmate = false; } {
    crewship.lockdown.agentUser.firstmateIdmap = true;
  }).config;
  idmapNestedWorkDirSys = (mkSystem { profiles.firstmate = true; } {
    crewship.lockdown.agentUser.firstmateIdmap = true;
    crewship.lockdown.agentUser.workDir = "/srv/crew-worktrees/agent-firstmate/sub/";
  }).config;
  idmapParentWorkDirSys = (mkSystem { profiles.firstmate = true; } {
    crewship.lockdown.agentUser.firstmateIdmap = true;
    crewship.lockdown.agentUser.workDir = "/srv/crew-worktrees/";
  }).config;
  idmapUndoFile =
    let
      rule = lib.findFirst (r: lib.hasInfix "crewship-firstmate-idmap/UNDO" r)
        (throw "firstmate idmap UNDO tmpfiles rule missing") idmapSys.systemd.tmpfiles.rules;
      parts = lib.splitString " - " rule;
    in
    builtins.elemAt parts 2;
  idmapTmpfilesPaths = map (r: builtins.elemAt (lib.splitString " " r) 1) idmapSys.systemd.tmpfiles.rules;

  blazeExecStarts = lib.concatStringsSep "\n" (
    lib.flatten (
      lib.mapAttrsToList (_: s: [
        (s.serviceConfig.ExecStartPre or "")
        (s.serviceConfig.ExecStart or "")
      ]) blazeSys.systemd.services
    )
  );

  # Build-time verification that:
  # 1. Every ExecStart/ExecStartPre /nix/store binary across all built user and Blaze system services exists and is executable,
  #    and every store path a user unit's command or script names is in its own home generation's closure.
  # 2. Moved units exist in home-files with expected key/value lines.
  # 3. Built crewship-skills-setup runs against a local fixture without touching /nix.
  # One list per home: a host gets one home, so another home's closure must not cover its gaps.
  closureOf = h: "${pkgs.closureInfo { rootPaths = [ h.activationPackage ]; }}/store-paths";
  agentAreaCheck = pkgs.runCommand "crewship-agent-area-check" { nativeBuildInputs = [ pkgs.python3 ]; } ''
    set -euo pipefail
    echo "Evaluated ${toString (builtins.length agentAreaAssertions)} agent-area assertions: ${toString (lib.all (x: x) agentAreaAssertions)}"
    # The home generation with every agent-area profile builds: home.packages merge into one buildEnv,
    # which fails when two packages carry the same path with different contents.
    test -x ${allAgentHome.activationPackage}/activate

    # 1. Parse every ExecStart and ExecStartPre from every built .service unit and verify its executable.
    python3 - "${agentSessionPkg}/bin/crewship-agent-session" \
              "${agentHome.home-files}/.config/systemd/user" "${closureOf homeConfigurations.agent}" \
              "${fleetHome.home-files}/.config/systemd/user" "${closureOf homeConfigurations.fleet}" \
              "${allHome.home-files}/.config/systemd/user" "${closureOf allAgentHome}" <<'PY'
    import os, pathlib, re, shlex, sys

    # A path a script names by a plain string, such as a file in the flake source, is not in the closure, so a
    # host that fetched the generation from a cache lacks it.
    store_ref = re.compile(r"/nix/store/[0-9a-z]{32}-[0-9A-Za-z+._?=-]+")

    def outside_closure(text, closure):
        return sorted(ref for ref in set(store_ref.findall(text)) if ref not in closure)

    checked = set()
    homes = list(zip(sys.argv[2::2], sys.argv[3::2]))
    assert len(homes) == 3, f"expected 3 homes with their closures, got {homes}"
    for d, closure_file in homes:
        closure = set(pathlib.Path(closure_file).read_text().split())
        root = pathlib.Path(d)
        assert root.is_dir(), f"missing unit dir {root}"
        for unit in sorted(root.glob("*.service")):
            for line in unit.read_text(encoding="utf-8").splitlines():
                if not (line.startswith("ExecStart=") or line.startswith("ExecStartPre=")):
                    continue
                cmd = line.split("=", 1)[1].strip().lstrip("-+@!:")
                prog = shlex.split(cmd)[0]
                missing = outside_closure(cmd, closure)
                if prog.startswith("/nix/store/"):
                    assert os.path.isfile(prog) and os.access(prog, os.X_OK), (
                        f"unit {unit.name}: ExecStart program not executable: {prog}"
                    )
                    checked.add(prog)
                    missing += outside_closure(pathlib.Path(prog).read_bytes().decode("utf-8", "replace"), closure)
                assert not missing, f"unit {unit.name}: names store paths outside the home closure: {missing}"

    blaze_execs = ${builtins.toJSON blazeExecStarts}
    for cmd in blaze_execs.splitlines():
        cmd = cmd.strip()
        if not cmd:
            continue
        prog = shlex.split(cmd)[0]
        assert os.path.isfile(prog) and os.access(prog, os.X_OK), (
            f"blaze system service program not executable: {prog}"
        )
        checked.add(prog)

    launcher = sys.argv[1]
    assert os.path.isfile(launcher) and os.access(launcher, os.X_OK), f"launcher not executable: {launcher}"
    checked.add(launcher)
    assert len(checked) >= 15, f"expected >=15 distinct verified Executables, got {len(checked)}"
    print(f"Verified {len(checked)} distinct ExecStart/ExecStartPre store executables.")
    PY

    # 2. Verify launcher flags, read-only guard paths, --expand-environment=no, and that root never chowns inside workDir.
    grep -q -- 'sudo --' "${agentSessionPkg}/bin/crewship-agent-session"
    grep -q -- '--expand-environment=no' "${agentSessionPkg}/bin/crewship-agent-session"
    grep -q -- '--working-directory=/srv/agent/work' "${agentSessionPkg}/bin/crewship-agent-session"
    grep -q -- 'HOME=/srv/agent/work/.agent-home' "${agentSessionPkg}/bin/crewship-agent-session"
    grep -q -- 'ReadOnlyPaths=/srv/agent/.npmrc' "${agentSessionPkg}/bin/crewship-agent-session"
    grep -q -- 'ReadOnlyPaths=/srv/agent/.config/uv/uv.toml' "${agentSessionPkg}/bin/crewship-agent-session"
    # Exercise the launcher branches with stub id, sudo and systemd-run: a command already running as
    # the agent account execs directly without sudo, and a crew call seeds the agent state, then asks
    # systemd-run for the agent sandbox, which reaches only localhost unless the host proxies its web traffic.
    mkdir -p "$TMPDIR/stubs"
    cat > "$TMPDIR/stubs/id" <<'SH'
    #!/bin/sh
    if [ "$1" = -u ] && [ "$2" = agent ]; then echo "''${LAUNCHER_AGENT_UID:-4242}"; else echo "''${LAUNCHER_SELF_UID:-1111}"; fi
    SH
    cat > "$TMPDIR/stubs/sudo" <<'SH'
    #!/bin/sh
    shift
    case "$1" in *crewship-agent-seed) echo seed >> "$LAUNCHER_ARGS.order"; exit 0 ;; esac
    exec "$@"
    SH
    cat > "$TMPDIR/stubs/systemd-run" <<'SH'
    #!/bin/sh
    echo systemd-run >> "$LAUNCHER_ARGS.order"
    printf '%s\n' "$@" > "$LAUNCHER_ARGS"
    SH
    chmod +x "$TMPDIR/stubs/id" "$TMPDIR/stubs/sudo" "$TMPDIR/stubs/systemd-run"
    PATH="$TMPDIR/stubs:$PATH" LAUNCHER_SELF_UID=4242 LAUNCHER_AGENT_UID=4242 LAUNCHER_ARGS="$TMPDIR/direct.args" \
      "${agentSessionPkg}/bin/crewship-agent-session" ${pkgs.bash}/bin/bash -c 'echo launcher-direct' > "$TMPDIR/direct.out"
    [ "$(cat "$TMPDIR/direct.out")" = launcher-direct ]
    [ ! -e "$TMPDIR/direct.args.order" ]
    PATH="$TMPDIR/stubs:$PATH" LAUNCHER_SELF_UID=1111 LAUNCHER_AGENT_UID=4242 LAUNCHER_ARGS="$TMPDIR/systemd-run.args" \
      "${agentSessionPkg}/bin/crewship-agent-session" ${pkgs.bash}/bin/bash -c 'true'
    [ "$(cat "$TMPDIR/systemd-run.args.order")" = "$(printf 'seed\nsystemd-run')" ]
    grep -Fx -- '--uid=agent' "$TMPDIR/systemd-run.args"
    grep -Fx -- '--expand-environment=no' "$TMPDIR/systemd-run.args"
    grep -Fx -- 'ProtectHome=tmpfs' "$TMPDIR/systemd-run.args"
    grep -Fx -- 'NoNewPrivileges=yes' "$TMPDIR/systemd-run.args"
    # cargo's target-dir is on the Rust build tmpfs, which ProtectSystem=strict would leave read-only.
    grep -Fx -- 'ReadWritePaths=-/var/cache/infinitary-rust-build' "$TMPDIR/systemd-run.args"
    grep -Fx -- '--working-directory=/srv/agent/work' "$TMPDIR/systemd-run.args"
    grep -Fx -- '--setenv=HOME=/srv/agent/work/.agent-home' "$TMPDIR/systemd-run.args"
    grep -Ex -- '--setenv=PATH=/nix/store/[^:]+(:/nix/store/[^:]+)*:/srv/agent/work/[.]agent-home/[.]local/bin:/usr/bin:/bin' "$TMPDIR/systemd-run.args"
    grep -Fx -- 'IPAddressDeny=any' "$TMPDIR/systemd-run.args"
    grep -Fx -- 'IPAddressAllow=localhost' "$TMPDIR/systemd-run.args"
    PATH="$TMPDIR/stubs:$PATH" LAUNCHER_SELF_UID=1111 LAUNCHER_AGENT_UID=4242 LAUNCHER_ARGS="$TMPDIR/proxy.args" \
      "${agentProxySessionPkg}/bin/crewship-agent-session" ${pkgs.bash}/bin/bash -c 'true'
    grep -Fx -- '--uid=agent' "$TMPDIR/proxy.args"
    if grep -F -- 'IPAddress' "$TMPDIR/proxy.args"; then
      echo "with hostWebProxy the launcher must not set an IP address filter: it blocks the proxy redirect" >&2
      exit 1
    fi
    if grep -q -- 'install -d' "${agentSessionPkg}/bin/crewship-agent-session"; then
      echo "launcher must never run install -d as root inside workDir" >&2
      exit 1
    fi

    # The Blaze mount check as built refuses a folder that is not an XFS mount (the build sandbox has none there).
    if mount_out="$(${pkgs.bash}/bin/bash ${pkgs.writeText "blaze-xfs-mount-check" blazeSys.system-manager.preActivationAssertions.crewshipBlazeXfsMount.script} 2>&1)"; then
      echo "the Blaze XFS mount check accepted a folder that is not an XFS mount" >&2
      exit 1
    fi
    [ "$mount_out" = "runner_up.blaze_xfs_mount must be an XFS mount (reflink); see docs/runner-up.md#blaze-on-an-xfs-image." ]
    # Confirm the io_uring pre-activation script names its store-copied probe (not run in the sandbox, whose host kernel may be Ubuntu 6.8).
    grep -q -- 'blaze-uring-check' ${pkgs.writeText "blaze-uring-check-unit" blazeSys.system-manager.preActivationAssertions.crewshipBlazeIoUring.script}

    # With start_services false /etc still gets the Blaze units as a managed host has them, with links that only a boot
    # follows: system-manager starts system-manager.target at every switch, so no Blaze link may sit there.
    staged=${offlineBlazeSys.build.etc.staticEnv}/systemd/system
    for unit in ${toString blazeCleanUnitNames}; do
      cmp "$staged/$unit" "${blazeSys.build.etc.staticEnv}/systemd/system/$unit"
    done
    sed 's/^WantedBy=default.target$/WantedBy=multi-user.target/' "$staged/blaze-pinned.service" \
      | cmp - "${blazeSys.build.etc.staticEnv}/systemd/system/blaze-pinned.service"
    test -e "$staged/default.target.wants/blaze-pinned.service"
    test -e "$staged/timers.target.wants/crewship-blaze-xfs-clean.timer"
    if ls "$staged"/system-manager.target.wants/ 2>/dev/null | grep -q blaze; then
      echo "with start_services false a Blaze unit is wanted by system-manager.target, which every switch starts" >&2
      exit 1
    fi

    # Firstmate ID-mapped mounts: default off, 4 dirs when shareProjects=true, 3 when false,
    # staged with no system-manager.target.wants when start_services=false, and ro store bind in launcher.
    test ! -e "${agentSys.build.etc.staticEnv}/systemd/system/home-crew-Dev-firstmate-state.mount"
    test ! -e "${agentSys.build.etc.staticEnv}/systemd/system/crewship-firstmate-mount-dirs.service"
    ${if !(builtins.tryEval (builtins.deepSeq idmapNoAgentSys.assertions true)).success then "true" else ''echo "expected assertion failure for firstmateIdmap with agentUser.enable=false" >&2; exit 1''}
    ${if !(builtins.tryEval (builtins.deepSeq idmapNoFirstmateSys.assertions true)).success then "true" else ''echo "expected assertion failure for firstmateIdmap with profiles.firstmate=false" >&2; exit 1''}
    ${if !(builtins.tryEval (builtins.deepSeq idmapNestedWorkDirSys.assertions true)).success then "true" else ''echo "expected assertion failure for workDir nested inside backing root" >&2; exit 1''}
    ${if !(builtins.tryEval (builtins.deepSeq idmapParentWorkDirSys.assertions true)).success then "true" else ''echo "expected assertion failure for backing root nested inside workDir with trailing slash" >&2; exit 1''}
    ${if builtins.length idmapTmpfilesPaths == builtins.length (lib.unique idmapTmpfilesPaths) then "true" else ''echo "duplicate tmpfiles paths in idmapSys" >&2; exit 1''}
    ${if idmapSys.users.users.agent.uid == 999 && idmapSys.users.groups.agent.gid == 986 then "true" else ''echo "agent uid/gid must be pinned to 999:986 when firstmateIdmap is true" >&2; exit 1''}

    idmap_etc=${idmapSys.build.etc.staticEnv}/systemd/system
    for d in state config data projects; do
      unit="home-crew-Dev-firstmate-$d.mount"
      test -f "$idmap_etc/$unit"
      grep -Fq "What=/srv/crew-worktrees/agent-firstmate/$d" "$idmap_etc/$unit"
      grep -Fq "Where=/home/crew/Dev/firstmate/$d" "$idmap_etc/$unit"
      grep -Fq 'Options=bind,nosuid,nodev,noexec,noatime,nosymfollow,X-mount.idmap=u:999:1000:1 g:986:1000:1' "$idmap_etc/$unit"
      grep -Fq 'RequiresMountsFor=/srv/crew-worktrees' "$idmap_etc/$unit"
      grep -Fq 'Requires=crewship-firstmate-mount-dirs.service' "$idmap_etc/$unit"
      grep -Fq 'After=crewship-firstmate-mount-dirs.service' "$idmap_etc/$unit"
    done
    test -f "$idmap_etc/crewship-firstmate-mount-dirs.service"
    grep -Fq 'After=local-fs-pre.target' "$idmap_etc/crewship-firstmate-mount-dirs.service"
    grep -Fq 'RequiresMountsFor=/home/crew' "$idmap_etc/crewship-firstmate-mount-dirs.service"
    grep -Fq 'RequiresMountsFor=/home/crew/Dev' "$idmap_etc/crewship-firstmate-mount-dirs.service"
    test ! -e "${idmapNoProjectsSys.build.etc.staticEnv}/systemd/system/home-crew-Dev-firstmate-projects.mount"

    idmap_staged=${offlineIdmapSys.build.etc.staticEnv}/systemd/system
    test -f "$idmap_staged/crewship-firstmate-mount-dirs.service"
    for d in state config data projects; do
      unit="home-crew-Dev-firstmate-$d.mount"
      test -f "$idmap_staged/$unit"
      test -e "$idmap_staged/multi-user.target.wants/$unit"
    done
    if ls "$idmap_staged"/system-manager.target.wants/ 2>/dev/null | grep -q firstmate; then
      echo "with start_services false a Firstmate ID-map unit is wanted by system-manager.target" >&2
      exit 1
    fi

    # Launcher binds for ID-mapped Firstmate (4 dirs vs 3 dirs, default unchanged).
    if grep -Fq 'crewship-firstmate-agent-root' "${agentSessionPkg}/bin/crewship-agent-session"; then
      echo "default launcher must not bind Firstmate when firstmateIdmap is false" >&2
      exit 1
    fi
    PATH="$TMPDIR/stubs:$PATH" LAUNCHER_SELF_UID=1111 LAUNCHER_AGENT_UID=4242 LAUNCHER_ARGS="$TMPDIR/idmap.args" \
      "${idmapSessionPkg}/bin/crewship-agent-session" ${pkgs.bash}/bin/bash -c 'true'
    ro_line="$(grep -E '^BindReadOnlyPaths=.+crewship-firstmate-agent-root:/srv/firstmate$' "$TMPDIR/idmap.args")"
    ro_src="''${ro_line#BindReadOnlyPaths=}"
    ro_src="''${ro_src%:/srv/firstmate}"
    test -d "$ro_src/bin"
    test ! -e "$ro_src/.git"
    test ! -e "$ro_src/desk-scripts"
    for d in state config data projects; do
      test -d "$ro_src/$d"
      [ -z "$(ls -A "$ro_src/$d")" ]
      grep -Fx -- "BindPaths=/srv/crew-worktrees/agent-firstmate/$d:/srv/firstmate/$d" "$TMPDIR/idmap.args"
    done
    PATH="$TMPDIR/stubs:$PATH" LAUNCHER_SELF_UID=1111 LAUNCHER_AGENT_UID=4242 LAUNCHER_ARGS="$TMPDIR/idmap3.args" \
      "${idmapNoProjectsSessionPkg}/bin/crewship-agent-session" ${pkgs.bash}/bin/bash -c 'true'
    if grep -Fq '/srv/firstmate/projects' "$TMPDIR/idmap3.args"; then
      echo "launcher must not bind projects when shareProjects is false" >&2
      exit 1
    fi
    grep -Fq 'd /srv/firstmate 0755 root root -' ${pkgs.writeText "idmap-tmpfiles" (lib.concatStringsSep "\n" idmapSys.systemd.tmpfiles.rules)}
    grep -Fq 'crewship-firstmate-idmap/UNDO' ${pkgs.writeText "idmap-tmpfiles" (lib.concatStringsSep "\n" idmapSys.systemd.tmpfiles.rules)}
    grep -Fq 'firstmateIdmap = false;' ${idmapUndoFile}
    grep -Fq 'umount /home/crew/Dev/firstmate/state' ${idmapUndoFile}
    grep -Fq 'rmdir /home/crew/Dev/firstmate/state' ${idmapUndoFile}
    grep -Fq 'chown crew:crew /home/crew/Dev/firstmate/state' ${idmapUndoFile}
    grep -Fq 'cp -aT /srv/crew-worktrees/agent-firstmate/state' ${idmapUndoFile}
    grep -Fq 'check_dir "/srv/crew-worktrees" "0:0:755"' ${pkgs.writeText "idmap-preact" idmapSys.system-manager.preActivationAssertions.crewshipFirstmateIdmap.script}
    grep -Fq 'check_dir "$backing_root" "0:0:755"' ${pkgs.writeText "idmap-preact" idmapSys.system-manager.preActivationAssertions.crewshipFirstmateIdmap.script}
    grep -Fq 'check_dir "$agent_fm_dir" "0:0:755"' ${pkgs.writeText "idmap-preact" idmapSys.system-manager.preActivationAssertions.crewshipFirstmateIdmap.script}
    grep -Fq 'Refusing symlink at $workspace_dir.' ${pkgs.writeText "idmap-preact" idmapSys.system-manager.preActivationAssertions.crewshipFirstmateIdmap.script}
    grep -Fq 'must not sit inside Firstmate backing root' ${pkgs.writeText "idmap-preact" idmapSys.system-manager.preActivationAssertions.crewshipFirstmateIdmap.script}

    # 3. Verify moved units exist in golden home-files with expected content.
    grep -q -- 'chrome-autoprune-python' "${agentHome.home-files}/.config/systemd/user/chrome-autoprune.service"
    grep -q -- 'OnUnitActiveSec=300s' "${agentHome.home-files}/.config/systemd/user/chrome-autoprune.timer"
    grep -q -- 'FM_HOME=/home/crew/Dev/firstmate' "${agentHome.home-files}/.config/systemd/user/fm-main-dead-man-switch.service"
    grep -q -- 'OnUnitActiveSec=1min' "${agentHome.home-files}/.config/systemd/user/fm-main-dead-man-switch.timer"
    grep -q -- 'PI_CONFIG_FILES=/home/crew/.no-mistakes/omp-config.yml' "${agentHome.home-files}/.config/systemd/user/no-mistakes-daemon-.service.d/crewship.conf"
    grep -q -- 'crewboard serve --socket %t/crewboard.sock' "${fleetHome.home-files}/.config/systemd/user/crewboard.service"
    grep -q -- 'crewboard github-sink --repo i098/board --issue 7' "${fleetHome.home-files}/.config/systemd/user/crewboard-github-sink.service"

    # Run the token-suggestions report and then the timer's --check-cycle unit as built. The scripts keep the
    # generation's links (Python finds the sibling modules beside the resolved script), and config.json is a link,
    # as home-manager installs it. Both print the same refusal for any error, so each must succeed.
    ts_dir="$TMPDIR/token-suggestions"
    mkdir -p "$ts_dir" "$TMPDIR/ts-home"
    cp -P '${allHome.home-files}/.local/share/crewship/token-suggestions/'*.py "$ts_dir/"
    cat > "$TMPDIR/ts-saved-report.json" <<'JSON'
    {"schema": "caveman.learn.v1", "basis": "inferred", "window": {"from": "2026-10-19T07:00:00+00:00", "to": "2026-10-20T07:00:00+00:00"}, "caveats": [], "sinks": []}
    JSON
    printf '{"fm_home": "%s", "snapshots": ["%s"]}\n' "$TMPDIR/ts-home" "$TMPDIR/ts-saved-report.json" > "$TMPDIR/ts-config.json"
    ln -s "$TMPDIR/ts-config.json" "$ts_dir/config.json"
    ts_line() {
      sed -n '/^ExecStart=/{s|^ExecStart=||;s|/home/crew/.local/share/crewship/token-suggestions|'"$ts_dir"'|g;p}' \
        "${allHome.home-files}/.config/systemd/user/$1"
    }
    # The cutoff selects the Pacific day 2026-10-19 (07:00 to 07:00 UTC), which the saved report's window covers.
    ts_out="$(eval "$(ts_line crewship-token-suggestions.service) --cutoff 2026-10-20T16:00:00+00:00" 2>&1)" || true
    if [ "$ts_out" != "Token suggestions published." ]; then
      printf 'token-suggestions report did not publish:\n%s\n' "$ts_out" >&2
      exit 1
    fi
    ts_out="$(eval "$(ts_line crewship-token-suggestions-check.service)" 2>&1)" || true
    if [ "$ts_out" != "Completed report cycle verified." ]; then
      printf 'token-suggestions --check-cycle refused a completed cycle:\n%s\n' "$ts_out" >&2
      exit 1
    fi

    # 4. Run the built crewship-skills-setup script starting from a pre-Nix home with a hand-placed
    # private skill (`mine`) and rule (`mine.md`), plus a private source override + executable public script + grouped skills,
    # then run the public-only crewship-skills-setup (simulating private_source removal) and verify private_source items are
    # cleaned up while hand-placed private items survive and public break-it is restored.
    fixture="$TMPDIR/private-skills-fixture"
    fake_home="$TMPDIR/fake-home"
    mkdir -p "$fixture/demo-priv" "$fixture/break-it" "$fixture/rules" \
      "$fake_home/.omp/agent/skills/mine" "$fake_home/.claude/skills/mine" \
      "$fake_home/.omp/agent/skills/priv-grp/alpha" "$fake_home/.omp/agent/skills/priv-grp/beta" \
      "$fake_home/.claude/skills/priv-grp/alpha" "$fake_home/.claude/skills/priv-grp/beta" \
      "$fake_home/.omp/agent/rules" "$fake_home/.local/share/crewship"
    printf '# Hand-placed private skill\n' > "$fake_home/.omp/agent/skills/mine/SKILL.md"
    printf '# Hand-placed private skill\n' > "$fake_home/.claude/skills/mine/SKILL.md"
    printf '# Grouped private alpha\n' > "$fake_home/.omp/agent/skills/priv-grp/alpha/SKILL.md"
    printf '# Grouped private beta\n' > "$fake_home/.omp/agent/skills/priv-grp/beta/SKILL.md"
    printf '# Grouped private alpha\n' > "$fake_home/.claude/skills/priv-grp/alpha/SKILL.md"
    printf '# Grouped private beta\n' > "$fake_home/.claude/skills/priv-grp/beta/SKILL.md"
    ln -s priv-grp/alpha "$fake_home/.omp/agent/skills/alpha"
    ln -s priv-grp/beta "$fake_home/.omp/agent/skills/beta"
    ln -s priv-grp/alpha "$fake_home/.claude/skills/alpha"
    ln -s priv-grp/beta "$fake_home/.claude/skills/beta"
    printf '# Hand-placed private rule\n' > "$fake_home/.omp/agent/rules/mine.md"
    # A pre-Nix manifest can list a pinned skill, which home.file links (here a folder stands in for the link).
    mkdir -p "$fake_home/.claude/skills/vision"
    printf '# Pinned vision skill\n' > "$fake_home/.claude/skills/vision/SKILL.md"
    printf '{"skills/private":[],"rules/private":[],".omp/agent/skills":["alpha","beta","mine","priv-grp"],".claude/skills":["alpha","beta","mine","priv-grp","vision"],".omp/agent/rules":["mine.md"]}\n' \
      > "$fake_home/.local/share/crewship/skills.json"
    printf '# Demo private skill\n' > "$fixture/demo-priv/SKILL.md"
    printf '# Private override of break-it\n' > "$fixture/break-it/SKILL.md"
    printf '# Demo private rule\n' > "$fixture/rules/demo-priv.md"
    priv_script="$(sed -n 's/^ExecStart=//p' "${allHome.home-files}/.config/systemd/user/crewship-skills-setup.service")"
    test -x "$priv_script"
    sed "s|/tmp/crewship-private-skills-fixture|$fixture|g" "$priv_script" > "$TMPDIR/run-priv.sh"
    chmod +x "$TMPDIR/run-priv.sh"
    HOME="$fake_home" "$TMPDIR/run-priv.sh"
    test -f "$fake_home/.claude/skills/vision/SKILL.md"
    test "$(${pkgs.jq}/bin/jq -c '.[".claude/skills"] | index("vision")' "$fake_home/.local/share/crewship/skills.json")" = null
    test -f "$fake_home/.omp/agent/skills/mine/SKILL.md"
    test -f "$fake_home/.claude/skills/mine/SKILL.md"
    test -f "$fake_home/.omp/agent/skills/alpha/SKILL.md"
    test -f "$fake_home/.omp/agent/skills/beta/SKILL.md"
    test -L "$fake_home/.omp/agent/skills/alpha"
    test -f "$fake_home/.omp/agent/rules/mine.md"
    test -f "$fake_home/.omp/agent/skills/demo-priv/SKILL.md"
    test -f "$fake_home/.claude/skills/demo-priv/SKILL.md"
    test -f "$fake_home/.omp/agent/rules/demo-priv.md"
    test -f "$fake_home/.omp/agent/skills/app-dashboard/SKILL.md"
    test -f "$fake_home/.claude/skills/landing-marketing/SKILL.md"
    test -x "$fake_home/.omp/agent/skills/pr-preview/pr_preview.py"
    grep -q 'Private override of break-it' "$fake_home/.omp/agent/skills/break-it/SKILL.md"
    grep -q 'Private override of break-it' "$fake_home/.claude/skills/break-it/SKILL.md"

    pub_script="$(sed -n 's/^ExecStart=//p' "${pubSkillsHome.home-files}/.config/systemd/user/crewship-skills-setup.service")"
    test -x "$pub_script"
    HOME="$fake_home" "$pub_script"
    test -f "$fake_home/.omp/agent/skills/mine/SKILL.md"
    test -f "$fake_home/.omp/agent/rules/mine.md"
    test ! -e "$fake_home/.omp/agent/skills/demo-priv"
    test ! -e "$fake_home/.claude/skills/demo-priv"
    test ! -e "$fake_home/.omp/agent/rules/demo-priv.md"
    test -f "$fake_home/.omp/agent/skills/break-it/SKILL.md"
    if grep -q 'Private override of break-it' "$fake_home/.omp/agent/skills/break-it/SKILL.md"; then
      echo "removing private_source must restore public break-it skill" >&2
      exit 1
    fi
    test -f "$fake_home/.omp/agent/skills/app-dashboard/SKILL.md"
    test -x "$fake_home/.omp/agent/skills/pr-preview/pr_preview.py"

    touch $out
  '';
  # Review finding: an offline switch that removed token_suggestions deleted config.json while the timer could still
  # run, and a later install with new inputs then found no file to compare. Run the real step of two homes without
  # token suggestions in a home whose last generation linked config.json: managed, it stops the timer and then the
  # report; offline, it refuses while the timer is linked or the record says it may run.
  loggingSystemctl = pkgs.writeShellScript "logging-systemctl" ''
    printf '%s\n' "$*" >> "$SCTL_LOG"
    if [ "''${1-}" = "--user" ] && [ "''${2-}" = "show-environment" ] && [ -n "''${FAKE_MANAGER_ENV:-}" ]; then
      printf '%s\n' "$FAKE_MANAGER_ENV"
    fi
  '';
  tsRemovalStep = h: pkgs.writeText "stop-token-schedule"
    (builtins.replaceStrings [ h.systemd.user.systemctlPath ] [ "${loggingSystemctl}" ] h.home.activation.stopTokenScheduleForNewInputs.data);
  tsRemovalCheck = pkgs.runCommand "crewship-token-suggestions-removal-stops-or-refuses" { } ''
    set -euo pipefail
    export HOME=$TMPDIR/home SCTL_LOG=$TMPDIR/sctl.log XDG_RUNTIME_DIR=$TMPDIR/xdg
    ts=$HOME/.local/share/crewship/token-suggestions
    wants=$HOME/.config/systemd/user/timers.target.wants
    record=$HOME/.local/state/crewship/managed-user-units.json
    mkdir -p "$ts" "$wants" "$(dirname "$record")" "$XDG_RUNTIME_DIR"
    ${pkgs.python3}/bin/python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$XDG_RUNTIME_DIR/bus"
    sed "s|/home/crew/|$HOME/|g" ${tsRemovalStep agentHome} > managed.sh
    sed "s|/home/crew/|$HOME/|g" ${tsRemovalStep offlineAgentHome.config} > offline.sh
    # Home Manager's activation defines run; it differs only in a dry run.
    switch() { ${pkgs.bash}/bin/bash -euo pipefail -c 'run() { "$@"; }; . "$1"' step "$1"; }
    ln -s /nix/store/00000000000000000000000000000000-config.json "$ts/config.json"
    ln -s ../crewship-token-suggestions.timer "$wants/crewship-token-suggestions.timer"

    switch managed.sh
    printf -- '--user stop crewship-token-suggestions.timer\n--user stop crewship-token-suggestions.service\n' | cmp - "$SCTL_LOG"
    if switch offline.sh 2> err; then echo "offline removal went ahead while the timer was linked" >&2; exit 1; fi
    grep -qF "Enable service management" err
    rm "$wants/crewship-token-suggestions.timer"
    echo '{"crewship-token-suggestions.timer": {"wanted": true}}' > "$record"
    if switch offline.sh 2> err; then echo "offline removal went ahead while the record said the timer may run" >&2; exit 1; fi
    echo '{"crewship-token-suggestions.timer": {"wanted": false}}' > "$record"
    switch offline.sh
    # A config.json that no generation linked, as a pre-Nix release wrote it, is moved aside.
    rm "$ts/config.json" "$SCTL_LOG"
    echo '{}' > "$ts/config.json"
    switch managed.sh
    test ! -e "$SCTL_LOG"
    touch $out
  '';
  # Review finding: a rollback to main's home generation left a crew board the failed switch had started running, since
  # that generation's activation only starts timers. Run the rollback script of the failed generation the way
  # crewship-pull and bootstrap.sh do, against a stand-in for main's generation whose activate records current-home.
  # Worker caps: opt-in root-owned launchers and the two user slices. Enabled, the system exposes
  # the scripts through /etc and /usr/local/bin, and the home has both slices sized from host facts;
  # default configs have none of them.
  workerCapsDoc = roles.fleet // { fleet.worker_caps.enabled = true; };
  workerCapsSystem = mkSystem workerCapsDoc { };
  workerCapsHome = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ ../home/crew.nix (host workerCapsDoc) { crewship.facts.swaptotal_mb = 12287; } ];
  };
  workerCapsCheck = pkgs.runCommand "crewship-worker-caps-check" { } ''
    set -euo pipefail
    compare() { if ! cmp -s "$1" "$2"; then echo "$3 differs" >&2; exit 1; fi; }
    test -x ${workerCapsSystem.config.environment.etc."crewship/fm-job".source}
    test -x ${workerCapsSystem.config.environment.etc."crewship/fm-job-selftest".source}
    test -x ${workerCapsSystem.config.environment.etc."crewship/fm-agent-scope".source}
    compare ${workerCapsSystem.config.environment.etc."crewship/fm-job".source} ${../../blueprint/fleet/host/fm-job} fm-job
    compare ${workerCapsSystem.config.environment.etc."crewship/fm-job-selftest".source} ${../../blueprint/fleet/host/fm-job-selftest} fm-job-selftest
    compare ${workerCapsSystem.config.environment.etc."crewship/fm-agent-scope".source} ${../../blueprint/fleet/host/fm-agent-scope} fm-agent-scope
    printf '%s\n' ${lib.escapeShellArg (lib.concatStringsSep "\n" workerCapsSystem.config.systemd.tmpfiles.rules)} | grep -qxF 'L+ /usr/local/bin/fm-job - root root - /etc/crewship/fm-job'
    printf '%s\n' ${lib.escapeShellArg (lib.concatStringsSep "\n" workerCapsSystem.config.systemd.tmpfiles.rules)} | grep -qxF 'L+ /usr/local/bin/fm-job-selftest - root root - /etc/crewship/fm-job-selftest'
    printf '%s\n' ${lib.escapeShellArg (lib.concatStringsSep "\n" workerCapsSystem.config.systemd.tmpfiles.rules)} | grep -qxF 'L+ /usr/local/bin/fm-agent-scope - root root - /etc/crewship/fm-agent-scope'

    jobs=${workerCapsHome.config.home-files}/.config/systemd/user/fm-jobs.slice
    agents=${workerCapsHome.config.home-files}/.config/systemd/user/fm-agents.slice
    grep -qx 'MemoryMax=30%' "$jobs"
    grep -qx 'MemorySwapMax=0' "$jobs"
    grep -qx 'TasksMax=1536' "$jobs"
    grep -qx 'CPUQuota=400%' "$jobs"
    grep -qx 'CPUWeight=20' "$jobs"
    grep -qx 'MemoryMax=60%' "$agents"
    grep -qx 'MemorySwapMax=8191M' "$agents"
    grep -qx 'TasksMax=8192' "$agents"
    if grep -q '^MemoryHigh' "$agents"; then echo "fm-agents.slice sets MemoryHigh" >&2; exit 1; fi

    # The opt-in is off by default: neither role ships the launchers or slices.
    ${lib.concatMapStrings (role: ''
      if printf '%s\n' ${lib.escapeShellArg (lib.concatStringsSep "\n" (lib.attrNames systemConfigs.${role}.config.environment.etc))} | grep -qx 'crewship/fm-job'; then
        echo "default ${role} config exposes fm-job" >&2; exit 1
      fi
      if printf '%s\n' ${lib.escapeShellArg (lib.concatStringsSep "\n" systemConfigs.${role}.config.systemd.tmpfiles.rules)} | grep -q 'fm-job'; then
        echo "default ${role} config links fm-job" >&2; exit 1
      fi
      test ! -e ${homeConfigurations.${role}.config.home-files}/.config/systemd/user/fm-jobs.slice
      test ! -e ${homeConfigurations.${role}.config.home-files}/.config/systemd/user/fm-agents.slice
    '') [ "agent" "fleet" ]}
    touch $out
  '';
  # Home Manager links ~/.profile and ~/.bashrc into the read-only store, so an activation step that writes either
  # one fails the home switch with Permission denied and the host rolls back. The build-gate PATH order and the fleet
  # browser defaults come from programs.bash instead: run each home's own files in a login and an interactive shell.
  shellRcCheck = let
    forbiddenFiles = [ ".profile" ".bashrc" ".bash_profile" ];
    writesFileLine = file: line:
      lib.hasInfix file line
      && (let
        q = builtins.replaceStrings [ "." ] [ "\\." ] file;
        pat = "((touch|mv|cp|install|tee|sed|rm|ln)[[:space:]][^;]*${q}|>>?[[:space:]]*[\"']?[^[:space:];]*${q})";
      in builtins.match ".*${pat}.*" line != null);
    writesShellRc = text:
      let lines = lib.splitString "\n" text; in
      lib.any (f: lib.any (writesFileLine f) lines) forbiddenFiles;
    rcWriters = h: lib.attrNames (lib.filterAttrs
      (_: e: writesShellRc (e.data or ""))
      h.home.activation);
    symlinkWriters = h:
      let
        managed = lib.attrNames (lib.filterAttrs (name: val:
          !(lib.hasInfix "out-of-store" (toString (val.source or "")))
          && lib.hasPrefix ".config/systemd/user/" name
        ) h.home.file);
        writesTarget = text: target:
          lib.hasInfix target text
          && lib.any (writesFileLine target) (lib.splitString "\n" text);
      in
      lib.attrNames (lib.filterAttrs (step: e:
        step != "crewshipBackupOldPaths"
        && lib.any (writesTarget (e.data or "")) managed
      ) h.home.activation);
    writers = rcWriters allHome ++ rcWriters fleetHome;
    hmWriters = symlinkWriters allHome ++ symlinkWriters fleetHome;
  in
  assert writers == [ ] || throw "activation steps write the Home Manager .profile, .bashrc, or .bash_profile: ${toString writers}";
  assert hmWriters == [ ] || throw "activation steps write a Home Manager systemd symlink: ${toString hmWriters}";
  assert writesShellRc "touch \"$HOME/.profile\"";
  assert writesShellRc "mv -f x '$HOME/.bashrc'";
  assert writesShellRc "echo hi >> $HOME/.bash_profile";
  pkgs.runCommand "crewship-shell-rc-from-programs-bash" { } ''
    set -euo pipefail
    # Runs bash on the home's own .bash_profile (login) or .bashrc (interactive) and prints what $2 expands to.
    shell_reads() {
      home=$TMPDIR/home-$RANDOM
      mkdir -p "$home/oss-fleet/browsers"
      # The files name the fixture's home, /home/crew, as the host's own files name its home.
      for f in .bash_profile .profile .bashrc; do sed "s|/home/crew/|$home/|g" "$1/$f" > "$home/$f"; done
      if [ -e "$1/oss-fleet/browsers/env.sh" ]; then cp "$1/oss-fleet/browsers/env.sh" "$home/oss-fleet/browsers/"; fi
      # The rustup dir first and the shim dir last: the order a fresh login has before the gate block.
      HOME=$home PATH="$home/.cargo/bin:${pkgs.coreutils}/bin:${pkgs.gnugrep}/bin:$home/.local/bin" \
        ${pkgs.bash}/bin/bash $3 -c "printf '%s' \"$2\"" < /dev/null 2>/dev/null | sed "s|$home|~|g"
    }
    for mode in --login -i; do
      path=$(shell_reads ${allHome.home-files} '$PATH' $mode)
      case "$path" in "~/.local/bin:~/.cargo/bin:"*) ;; *) echo "build gate: bash $mode PATH is $path" >&2; exit 1 ;; esac
      tier=$(shell_reads ${fleetHome.home-files} '$FLEET_BROWSER_TIER' $mode)
      test "$tier" = obscura || { echo "fleet browsers: bash $mode FLEET_BROWSER_TIER is '$tier'" >&2; exit 1; }
    done
    touch $out
  '';
  hostModuleRulesCheck =
    let
      nixosMod = import ../system/nixos.nix { inherit home-manager; };
      evalNixos = extra: (import (pkgs.path + "/nixos/lib/eval-config.nix") {
        system = pkgs.stdenv.hostPlatform.system;
        modules = [
          nixosMod
          {
            system.stateVersion = "26.11";
            boot.loader.grub.enable = false;
            fileSystems."/" = { device = "/dev/null"; fsType = "ext4"; };
            crewship = {
              config.profiles = { agents = true; firstmate = true; };
              facts = { processor_vcpus = 2; memtotal_mb = 4096; swaptotal_mb = 0; };
            };
          }
          extra
        ];
      }).config;
      systemdDropInFailures = extra:
        builtins.filter (a: !a.assertion && lib.hasInfix "systemd.packages" a.message)
          (evalNixos extra).assertions;
      cleanOk = systemdDropInFailures { } == [ ];
      badUserRejected = systemdDropInFailures {
        environment.etc."systemd/user/app.slice.d/bad.conf".text = "x\n";
      } != [ ];
      badSystemRejected = systemdDropInFailures {
        environment.etc."systemd/system/foo.service.d/bad.conf".text = "x\n";
      } != [ ];
      parityChecks = lib.concatMap (role:
        let
          sys = systemConfigs.${role}.config;
          etcDropIns = lib.filter
            (name: lib.hasPrefix "systemd/user/" name || lib.hasPrefix "systemd/system/" name)
            (lib.attrNames sys.environment.etc);
          pkgDirs = map (p: "${p}") sys.systemd.packages;
        in
        map (name: ''
          found=0
          for d in ${lib.escapeShellArgs pkgDirs}; do
            if [ -e "$d/lib/${name}" ]; then found=1; break; fi
          done
          if [ "$found" != 1 ]; then
            echo "${role}: environment.etc.${name} lacks a matching systemd.packages entry at lib/${name}" >&2
            exit 1
          fi
        '') etcDropIns
      ) [ "agent" "fleet" ];
    in
    assert cleanOk || throw "clean NixOS evaluation failed systemd.packages assertion";
    assert badUserRejected || throw "NixOS evaluation accepted environment.etc.systemd/user drop-in";
    assert badSystemRejected || throw "NixOS evaluation accepted environment.etc.systemd/system drop-in";
    pkgs.runCommand "crewship-host-module-rules" { } ''
      set -euo pipefail
      ${lib.concatStringsSep "\n" parityChecks}
      touch $out
    '';
  rollbackCheck = let
    managed = "${homeConfigurations.agent.activationPackage}/crewship-home-rollback";
    offline = "${offlineAgentHome.activationPackage}/crewship-home-rollback";
    imessageStep = pkgs.writeText "units-step" homeConfigurations.agent.config.home.activation.manageUserUnits.data;
  in pkgs.runCommand "crewship-home-rollback-stops-what-the-failed-switch-started" { } ''
    set -euo pipefail
    export HOME=$TMPDIR/home SCTL_LOG=$TMPDIR/sctl.log XDG_RUNTIME_DIR=$TMPDIR/xdg CREWSHIP_SYSTEMCTL=${loggingSystemctl}
    record=$HOME/.local/state/crewship/managed-user-units.json
    mkdir -p "$XDG_RUNTIME_DIR"
    ${pkgs.python3}/bin/python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$XDG_RUNTIME_DIR/bus"
    unit() { mkdir -p "$1/home-files/.config/systemd/user/default.target.wants"; printf "$3" > "$1/home-files/.config/systemd/user/$2"
      ln -s "../$2" "$1/home-files/.config/systemd/user/default.target.wants/$2"; }
    unit main vnc.service '[Service]\nType=simple\nExecStart=/nix/store/00000000000000000000000000000000-vnc-1/bin/vnc\n'
    unit failed vnc.service '[Service]\nType=simple\nExecStart=/nix/store/11111111111111111111111111111111-vnc-2/bin/vnc\n'
    unit failed crewboard.service '[Service]\nType=simple\nExecStart=/nix/store/22222222222222222222222222222222-crewboard/bin/crewboard\n'
    printf '#!/bin/sh\nreadlink "$HOME/.local/state/home-manager/gcroots/current-home" > "$TMPDIR/current-home"\n' > main/activate
    chmod +x main/activate
    # The switch from main's generation passes and starts the crew board; then crewship-verify fails.
    CREWSHIP_OLD_GEN_PATH=$PWD/main CREWSHIP_NEW_GEN_PATH=$PWD/failed $(grep -o '/nix/store/[^ ]*-crewship-manage-user-units' ${managed} | head -n 1)
    grep -qx -- '--user start crewboard.service' "$SCTL_LOG"
    cp "$record" record-after-switch
    rm "$SCTL_LOG"

    ${managed} "$PWD/failed" "$PWD/main"
    test "$(cat "$TMPDIR/current-home")" = "$PWD/failed"
    grep -qx -- '--user stop crewboard.service' "$SCTL_LOG"
    grep -qx -- '--user restart vnc.service' "$SCTL_LOG"
    if grep -q crewboard "$record"; then echo "the record still names the stopped crew board" >&2; exit 1; fi

    # With start_services false the rollback makes no systemd call, and the record keeps the board for a managed switch.
    rm "$SCTL_LOG"
    cp record-after-switch "$record"
    ${offline} "$PWD/failed" "$PWD/main"
    test ! -e "$SCTL_LOG"
    grep -q crewboard "$record"

    # A generation from this module on manages its units when activated, so the script adds no second pass.
    touch main/crewship-home-rollback
    ${managed} "$PWD/failed" "$PWD/main"
    test ! -e "$SCTL_LOG"

    # Review finding: an imessage-deploy.ts needed result other than 0 or 3 fails the units step, so a
    # broken check never lets a switch pass without the staged bridge. Also, STATE_DIRECTORY from a caller
    # such as an older crewship-pull must be unset before both imessage-deploy.ts calls.
    # The stand-in bun runs the script with sh.
    mkdir -p "$HOME/.local/bin" "$HOME/.local/share/crewship/imessage/stage"
    printf '#!/bin/sh\nif [ -n "''${STATE_DIRECTORY+x}" ]; then\n  echo "STATE_DIRECTORY leaked to imessage-deploy.ts ''${1:-deploy}: $STATE_DIRECTORY" >&2\n  exit 9\nfi\necho "''${1:-deploy}" >> "$TMPDIR/deploy-calls"\nif [ "$1" = needed ]; then exit "$NEEDED_RC"; fi\nif [ "''${DEPLOY_RC:-0}" -ne 0 ]; then exit "$DEPLOY_RC"; fi\necho deployed > "$TMPDIR/deployed"\n' > "$HOME/.local/bin/imessage-deploy.ts"
    printf '#!/bin/sh\necho "$*" >> "$TMPDIR/selfheal-calls"\n' > "$HOME/.local/bin/imessage-selfheal.ts"
    chmod +x "$HOME/.local/bin/imessage-deploy.ts" "$HOME/.local/bin/imessage-selfheal.ts"
    calls=$TMPDIR/deploy-calls
    alerts=$TMPDIR/selfheal-calls
    # The activation's own units step, as a switch runs it with set -e.
    cred=$HOME/.config/credstore.encrypted/photon-project-secret.cred
    write_cred() { mkdir -p "$(dirname "$cred")"; printf 'fixture-credential' > "$cred"; }
    units_step() {
      need_rc=$1 leaked_state=$2 creds=$3
      if [ "$creds" = present ]; then
        write_cred
        PHOTON_PROJECT_ID=fixture-id PHOTON_PROJECT_SECRET=fixture-secret \
          NEEDED_RC=$need_rc STATE_DIRECTORY=$leaked_state oldGenPath=$PWD/failed newGenPath=$PWD/failed \
          sh -ec "$(sed -e 's|[^" ]*/bin/bun"|sh"|' ${imessageStep})"
      else
        env -u PHOTON_PROJECT_ID -u PHOTON_PROJECT_SECRET \
          NEEDED_RC=$need_rc STATE_DIRECTORY=$leaked_state oldGenPath=$PWD/failed newGenPath=$PWD/failed \
          sh -ec "$(sed -e 's|[^" ]*/bin/bun"|sh"|' ${imessageStep})"
      fi
    }
    # Without the Photon credential file the deploy is skipped with a log line and urgent deploy alert, and the switch still ends healthy.
    rm -f "$calls" "$alerts" "$TMPDIR/deployed" "$cred"
    skip_log=$(units_step 0 "$TMPDIR/root-state" absent 2>&1) || { echo "units step failed while skipping the deploy" >&2; exit 1; }
    test ! -e "$calls"
    test ! -e "$TMPDIR/deployed"
    case "$skip_log" in
      *"iMessage deploy skipped"*) ;;
      *) echo "expected the units step to log the skipped iMessage deploy: $skip_log" >&2; exit 1 ;;
    esac
    grep -q '^deploy-failed PHOTON_PROJECT_ID is not set or the photon-project-secret credential file is missing or empty$' "$alerts"
    # Repeating a skipped switch invokes deploy-failed again (deduplicated inside selfheal.ts) and exits 0.
    rm -f "$alerts"
    units_step 0 "$TMPDIR/root-state" absent >/dev/null 2>&1
    grep -q '^deploy-failed PHOTON_PROJECT_ID is not set or the photon-project-secret credential file is missing or empty$' "$alerts"
    # The secret in an environment variable is not a credential: without the file the deploy is skipped and nothing is imported.
    rm -f "$SCTL_LOG" "$alerts"
    skip_log=$(PHOTON_PROJECT_ID=fixture-id PHOTON_PROJECT_SECRET=fixture-secret \
      NEEDED_RC=0 STATE_DIRECTORY="$TMPDIR/root-state" oldGenPath=$PWD/failed newGenPath=$PWD/failed \
      sh -ec "$(sed -e 's|[^" ]*/bin/bun"|sh"|' ${imessageStep})" 2>&1) || { echo "units step failed while skipping the deploy for an env secret" >&2; exit 1; }
    case "$skip_log" in
      *"iMessage deploy skipped"*) ;;
      *) echo "expected the units step to skip the deploy when only an env secret is set: $skip_log" >&2; exit 1 ;;
    esac
    test ! -e "$calls"
    if grep -q PHOTON_PROJECT_SECRET "$SCTL_LOG"; then echo "units step passed PHOTON_PROJECT_SECRET to systemctl" >&2; exit 1; fi
    mkdir -p "$(dirname "$cred")"
    : > "$cred"
    rm -f "$alerts"
    skip_log=$(units_step 0 "$TMPDIR/root-state" absent 2>&1) || { echo "units step failed while skipping the deploy for an empty credential" >&2; exit 1; }
    case "$skip_log" in
      *"iMessage deploy skipped"*) ;;
      *) echo "expected the units step to skip the deploy for an empty credential file: $skip_log" >&2; exit 1 ;;
    esac
    test ! -e "$calls"
    grep -q '^deploy-failed PHOTON_PROJECT_ID is not set or the photon-project-secret credential file is missing or empty$' "$alerts"
    # import-environment failure skips deploy, alerts with its reason, and exits 0.
    rm -f "$calls" "$alerts"
    import_fail_bin=$TMPDIR/import-fail-systemctl
    printf '#!/bin/sh\nif [ "$2" = "import-environment" ]; then exit 1; fi\nexec ${loggingSystemctl} "$@"\n' > "$import_fail_bin"
    chmod +x "$import_fail_bin"
    CREWSHIP_SYSTEMCTL=$import_fail_bin units_step 0 "$TMPDIR/root-state" present >/dev/null 2>&1
    test ! -e "$calls"
    grep -q '^deploy-failed could not pass PHOTON_PROJECT_ID to the user manager$' "$alerts"
    # The project ID present in the user manager plus the credential file are enough without activation variables.
    write_cred
    rm -f "$calls" "$alerts"
    export FAKE_MANAGER_ENV="PHOTON_PROJECT_ID=fixture-id"
    units_step 0 "$TMPDIR/root-state" absent
    test "$(cat "$calls")" = needed
    grep -qx 'deploy-ok' "$alerts"
    unset FAKE_MANAGER_ENV
    # Activation credentials are imported by name only, never the secret.
    rm -f "$calls" "$alerts" "$SCTL_LOG"
    units_step 0 "$TMPDIR/root-state" present
    test "$(cat "$calls")" = needed
    grep -qx -- '--user import-environment PHOTON_PROJECT_ID' "$SCTL_LOG"
    if grep -q PHOTON_PROJECT_SECRET "$SCTL_LOG"; then echo "units step imported PHOTON_PROJECT_SECRET" >&2; exit 1; fi
    rm -f "$calls" "$alerts"
    for leaked_state in "$TMPDIR/root-state" ""; do
      units_step 0 "$leaked_state" present
      test "$(cat "$calls")" = needed
      grep -qx 'deploy-ok' "$alerts"
      test ! -e "$TMPDIR/deployed"
      rm -f "$calls" "$alerts"
      units_step 3 "$leaked_state" present
      printf 'needed\ndeploy\n' | cmp - "$calls"
      grep -qx 'deploy-ok' "$alerts"
      test -e "$TMPDIR/deployed"
      rm -f "$calls" "$alerts" "$TMPDIR/deployed"
    done
    # Second imessage-deploy.ts call failing exits with its status and invokes deploy-failed.
    rc=0
    DEPLOY_RC=1 units_step 3 "$TMPDIR/root-state" present || rc=$?
    if [ "$rc" -ne 1 ]; then echo "expected imessage-deploy.ts failure exit 1, got $rc" >&2; exit 1; fi
    grep -q '^deploy-failed imessage-deploy.ts failed with exit code 1$' "$alerts"
    rm -f "$calls" "$alerts" "$TMPDIR/deployed"
    rc=0
    units_step 1 "$TMPDIR/root-state" present || rc=$?
    if [ "$rc" -ne 1 ]; then echo "expected imessage-deploy.ts needed failure exit 1, got $rc" >&2; exit 1; fi
    grep -q '^deploy-failed imessage-deploy.ts needed failed with exit code 1$' "$alerts"
    test ! -e "$TMPDIR/deployed"
    touch $out
  '';
  # crewship-verify and the no-mistakes daemon run the home's omp-as-pi with a PATH that has no omp (the first live
  # agents switch rolled back on "omp not found on PATH"), so its preflight must find the pinned omp by itself.
  ompAsPiCheck = pkgs.runCommand "crewship-omp-as-pi-finds-omp" { } ''
    export HOME=$TMPDIR
    # coreutils and grep stand in for the host /usr/bin that crewship-verify's PATH holds.
    PATH=${pkgs.coreutils}/bin:${pkgs.gnugrep}/bin ${agentHome.home-files}/.no-mistakes/omp-as-pi/omp-as-pi --omp-as-pi-check
    touch $out
  '';
  imessageContractCases = [
    {
      name = "default";
      mod = { };
      credName = "photon-project-secret";
      credFile = "/home/crew/.config/credstore.encrypted/photon-project-secret.cred";
      activationCred = "\"$HOME/\".config/credstore.encrypted/photon-project-secret.cred";
      port = 8765;
      relay = null;
      relayUnit = null;
    }
    {
      name = "yaml-config";
      mod = {
        crewship.config.imessage = roles.fleet.imessage // {
          port = 9101;
          credential_name = "photon-alt";
          credential_file = "/etc/credstore.encrypted/photon-alt.cred";
          alert_relay_cmd = "/home/crew/.local/bin/relay --tag \"a\\b\"";
        };
      };
      credName = "photon-alt";
      credFile = "/etc/credstore.encrypted/photon-alt.cred";
      activationCred = "/etc/credstore.encrypted/photon-alt.cred";
      port = 9101;
      relay = "/home/crew/.local/bin/relay --tag \"a\\b\"";
      relayUnit = "Environment=\"FM_IMESSAGE_ALERT_RELAY_CMD=/home/crew/.local/bin/relay --tag \\\"a\\\\b\\\"\"";
    }
    {
      name = "nix-options";
      mod = {
        crewship.imessage = {
          port = 9202;
          credentialName = "photon-opt";
          credentialFile = "/home/crew/custom/photon-opt.cred";
          alertRelayCmd = "/usr/local/bin/amelia-relay";
        };
      };
      credName = "photon-opt";
      credFile = "/home/crew/custom/photon-opt.cred";
      activationCred = "\"$HOME/\"custom/photon-opt.cred";
      port = 9202;
      relay = "/usr/local/bin/amelia-relay";
      relayUnit = ''Environment="FM_IMESSAGE_ALERT_RELAY_CMD=/usr/local/bin/amelia-relay"'';
    }
  ];
  imessageBadPorts = [ 0 80 1023 65536 70000 ];
  imessageContractCheck =
    let
      badPortsRejected = lib.all
        (p: !(builtins.tryEval (builtins.deepSeq (evalHost { crewship.imessage.port = p; }).config.crewship.imessage.port true)).success)
        imessageBadPorts;
      assertCase = case:
        let
          h = (home-manager.lib.homeManagerConfiguration {
            inherit pkgs;
            modules = [ ../home/crew.nix (host roles.fleet) case.mod ];
          }).config;
          files = h.home.file;
          front = files.".config/systemd/user/fm-imessage.service".text;
          slot = files.".config/systemd/user/fm-imessage@.service".text;
          heal = files.".config/systemd/user/fm-imessage-heal@.service".text;
          check = files.".config/systemd/user/fm-imessage-check.service".text;
          act = h.home.activation.manageUserUnits.data;
          portLine = ''Environment="FM_IMESSAGE_PORT=${toString case.port}"'';
          credLine = "LoadCredentialEncrypted=${case.credName}:${case.credFile}";
          credNameLine = ''Environment="FM_IMESSAGE_PHOTON_CRED_NAME=${case.credName}"'';
          checkUnit = label: text:
            assertTrue (lib.hasInfix portLine text) "${case.name} ${label}: missing ${portLine}"
            && assertTrue (!(lib.hasInfix "FM_IMESSAGE_SEND" text)) "${case.name} ${label}: unexpected FM_IMESSAGE_SEND"
            && (if case.relayUnit == null
                then assertTrue (!(lib.hasInfix "FM_IMESSAGE_ALERT_RELAY_CMD" text)) "${case.name} ${label}: unexpected relay env"
                else assertTrue (lib.hasInfix case.relayUnit text) "${case.name} ${label}: missing ${case.relayUnit}");
        in
        assertTrue (lib.hasInfix portLine front) "${case.name} front: missing ${portLine}"
        && assertTrue (!(lib.hasInfix "FM_IMESSAGE_SEND" front)) "${case.name} front: unexpected FM_IMESSAGE_SEND"
        && checkUnit "slot" slot
        && checkUnit "heal" heal
        && checkUnit "check" check
        && assertTrue (lib.hasInfix credLine slot) "${case.name} slot: missing ${credLine}"
        && assertTrue (lib.hasInfix credNameLine slot) "${case.name} slot: missing ${credNameLine}"
        && assertTrue (lib.hasInfix "credential_file=${case.activationCred}" act) "${case.name} activation: missing credential_file=${case.activationCred}"
        && assertTrue (lib.hasInfix "the ${case.credName} credential file" act) "${case.name} activation: missing credential name"
        && assertTrue (lib.hasInfix "export FM_IMESSAGE_PORT=${lib.escapeShellArg (toString case.port)}" act) "${case.name} activation: missing port export"
        && assertTrue (!(lib.hasInfix "FM_IMESSAGE_SEND" act)) "${case.name} activation: unexpected FM_IMESSAGE_SEND"
        && (if case.relay == null
            then assertTrue (!(lib.hasInfix "FM_IMESSAGE_ALERT_RELAY_CMD" act)) "${case.name} activation: unexpected relay env"
            else assertTrue (lib.hasInfix "FM_IMESSAGE_ALERT_RELAY_CMD=${lib.escapeShellArg case.relay}" act) "${case.name} activation: missing relay env");
    in
    assert (assertTrue badPortsRejected "crewship.imessage.port must reject ports outside 1024..65535");
    assert (lib.all assertCase imessageContractCases);
    pkgs.runCommand "crewship-imessage-contract-check" { } "touch $out";
  tmpInodeGuardCheck =
    let
      agentUnits = systemConfigs.agent.config.environment.etc."systemd/system".source;
      agentRules = systemConfigs.agent.config.systemd.tmpfiles.rules;
      noAgentsCfg = mkSystem { profiles.agents = false; } { };
      noAgentsUnits = noAgentsCfg.config.environment.etc."systemd/system".source;
      disabledCfg = mkSystem { } { crewship.tmpInodeGuard.enable = false; };
      disabledUnits = disabledCfg.config.environment.etc."systemd/system".source;
      offlineCfg = mkSystem { start_services = false; } { };
      offlineStaged = offlineCfg.config.build.etc.staticEnv;
      assertGuard = cond: msg: if cond then true else throw "tmp-inode-guard check failed: ${msg}";
      undoRule = lib.findFirst (r: lib.hasPrefix "L+ /usr/local/share/tmp-inode-guard/UNDO - root root - " r) "" agentRules;
      sbinRule = lib.findFirst (r: lib.hasPrefix "L+ /usr/local/sbin/tmp-inode-guard - root root - " r) "" agentRules;
      undoPath = lib.removePrefix "L+ /usr/local/share/tmp-inode-guard/UNDO - root root - " undoRule;
      sbinPath = lib.removePrefix "L+ /usr/local/sbin/tmp-inode-guard - root root - " sbinRule;
      evalOk =
        assertGuard (systemConfigs.agent.config.crewship.tmpInodeGuard.enable == true) "agents profile must enable tmp-inode-guard"
        && assertGuard (systemConfigs.agent.config.crewship.tmpInodeGuard.thresholdPercent == 60) "default threshold must be 60"
        && assertGuard (systemConfigs.agent.config.crewship.tmpInodeGuard.ageMinutes == 720) "default ageMinutes must be 720"
        && assertGuard (systemConfigs.agent.config.systemd.units ? "tmp-inode-guard.service") "agents service missing"
        && assertGuard (systemConfigs.agent.config.systemd.units ? "tmp-inode-guard.timer") "agents timer missing"
        && assertGuard (undoRule != "") "UNDO tmpfiles rule missing"
        && assertGuard (sbinRule != "") "sbin tmpfiles rule missing"
        && assertGuard (noAgentsCfg.config.crewship.tmpInodeGuard.enable == false) "non-agents profile must disable tmp-inode-guard"
        && assertGuard (!(noAgentsCfg.config.systemd.units ? "tmp-inode-guard.service")) "non-agents profile must not emit service"
        && assertGuard (!(noAgentsCfg.config.systemd.units ? "tmp-inode-guard.timer")) "non-agents profile must not emit timer"
        && assertGuard (!(disabledCfg.config.systemd.units ? "tmp-inode-guard.service")) "disabled config must not emit service"
        && assertGuard (!(disabledCfg.config.systemd.units ? "tmp-inode-guard.timer")) "disabled config must not emit timer"
        && assertGuard (!(lib.any (r: lib.hasInfix "tmp-inode-guard" r) disabledCfg.config.systemd.tmpfiles.rules)) "disabled config must drop tmpfiles rules";
    in
    assert evalOk;
    pkgs.runCommand "crewship-tmp-inode-guard-check" { } ''
      svc='${agentUnits}/tmp-inode-guard.service'
      timer='${agentUnits}/tmp-inode-guard.timer'
      test -e "$svc"
      test -e "$timer"
      grep -q '^Type=oneshot$' "$svc"
      grep -q '^Nice=10$' "$svc"
      grep -q '^IOSchedulingClass=idle$' "$svc"
      grep -q 'THRESHOLD=60' "$svc"
      grep -q 'AGE_MIN=720' "$svc"
      grep -q 'WARN_PERCENT=80' "$svc"
      grep -q '^SuccessExitStatus=75$' "$svc"
      grep -q 'TASK_LIST=/var/lib/infinitary-worker/.config/infinitary/work/task-list.tsv' "$svc"
      grep -Eq 'FM_HOME=/[^ "]+/firstmate' "$svc"
      grep -Eq 'ALERT_USER=[a-z]+' "$svc"
      PATH= ${pkgs.bash}/bin/bash -c 'source <(${pkgs.gnugrep}/bin/grep "^export PATH=" ${sbinPath}); for tool in awk find quota runuser python3 bash; do command -v "$tool" >/dev/null || exit 1; done'
      grep -q '^ExecStart=${sbinPath}$' "$svc" || grep -Eq '^ExecStart=/nix/store/[^ ]+-tmp-inode-guard$' "$svc"
      grep -q '^export PATH=/nix/store/.*coreutils.*findutils.*gnugrep.*gawk' '${sbinPath}'
      grep -q '^OnBootSec=10min$' "$timer"
      grep -q '^OnUnitActiveSec=30min$' "$timer"
      grep -q '^Unit=tmp-inode-guard.service$' "$timer"
      test -L '${agentUnits}/system-manager.target.wants/tmp-inode-guard.timer'
      test -x '${sbinPath}'
      grep -q '^systemctl disable --now tmp-inode-guard.timer$' '${undoPath}'
      grep -q 'crewship.tmpInodeGuard.enable = false' '${undoPath}'
      grep -q '^systemctl daemon-reload$' '${undoPath}'

      test ! -e '${noAgentsUnits}/tmp-inode-guard.service'
      test ! -e '${noAgentsUnits}/tmp-inode-guard.timer'
      test ! -e '${disabledUnits}/tmp-inode-guard.service'
      test ! -e '${disabledUnits}/tmp-inode-guard.timer'

      # With start_services false, units stay staged without a system-manager.target.wants link.
      test -e '${offlineStaged}/systemd/system/tmp-inode-guard.service'
      test -e '${offlineStaged}/systemd/system/tmp-inode-guard.timer'
      test -e '${offlineStaged}/systemd/system/timers.target.wants/tmp-inode-guard.timer'
      if ls '${offlineStaged}'/systemd/system/system-manager.target.wants/ 2>/dev/null | grep -q tmp-inode-guard; then
        echo "with start_services false tmp-inode-guard is wanted by system-manager.target" >&2
        exit 1
      fi
      touch $out
    '';
  keySweepCheck =
    let
      agentUnits = systemConfigs.agent.config.environment.etc."systemd/system".source;
      agentRules = systemConfigs.agent.config.systemd.tmpfiles.rules;
      noAgentsCfg = mkSystem { profiles.agents = false; } { };
      noAgentsUnits = noAgentsCfg.config.environment.etc."systemd/system".source;
      disabledCfg = mkSystem { } { crewship.keySweep.enable = false; };
      disabledUnits = disabledCfg.config.environment.etc."systemd/system".source;
      offlineCfg = mkSystem { start_services = false; } { };
      offlineStaged = offlineCfg.config.build.etc.staticEnv;
      hostRowCfg = mkSystem { } { crewship.keySweep.expected = [ "^/etc/made-up\\.key$\tprivate-key\troot\troot\t600" ]; };
      libPathOf = rules: lib.removePrefix "L+ /usr/local/lib/crew-key-sweep - root root - " (lib.findFirst (r: lib.hasPrefix "L+ /usr/local/lib/crew-key-sweep - root root - " r) "" rules);
      hostRowLib = libPathOf hostRowCfg.config.systemd.tmpfiles.rules;
      assertKey = cond: msg: if cond then true else throw "key-sweep check failed: ${msg}";
      libRule = lib.findFirst (r: lib.hasPrefix "L+ /usr/local/lib/crew-key-sweep - root root - " r) "" agentRules;
      undoRule = lib.findFirst (r: lib.hasPrefix "L+ /usr/local/share/crew-key-sweep/UNDO - root root - " r) "" agentRules;
      libPath = libPathOf agentRules;
      undoPath = lib.removePrefix "L+ /usr/local/share/crew-key-sweep/UNDO - root root - " undoRule;
      evalOk =
        assertKey (systemConfigs.agent.config.crewship.keySweep.enable == true) "agents profile must enable key-sweep"
        && assertKey (systemConfigs.agent.config.systemd.units ? "crew-key-sweep.service") "agents sweep service missing"
        && assertKey (systemConfigs.agent.config.systemd.units ? "crew-key-sweep-start.service") "agents sweep start service missing"
        && assertKey (systemConfigs.agent.config.systemd.units ? "crew-key-sweep.timer") "agents sweep timer missing"
        && assertKey (libRule != "") "lib tmpfiles rule missing"
        && assertKey (undoRule != "") "UNDO tmpfiles rule missing"
        && assertKey (noAgentsCfg.config.crewship.keySweep.enable == false) "non-agents profile must disable key-sweep"
        && assertKey (!(noAgentsCfg.config.systemd.units ? "crew-key-sweep.service")) "non-agents profile must not emit sweep service"
        && assertKey (!(noAgentsCfg.config.systemd.units ? "crew-key-sweep-start.service")) "non-agents profile must not emit start service"
        && assertKey (!(noAgentsCfg.config.systemd.units ? "crew-key-sweep.timer")) "non-agents profile must not emit timer"
        && assertKey (!(disabledCfg.config.systemd.units ? "crew-key-sweep.service")) "disabled config must not emit sweep service"
        && assertKey (!(disabledCfg.config.systemd.units ? "crew-key-sweep.timer")) "disabled config must not emit timer"
        && assertKey (!(lib.any (r: lib.hasInfix "crew-key-sweep" r) disabledCfg.config.systemd.tmpfiles.rules)) "disabled config must drop tmpfiles rules";
    in
    assert evalOk;
    pkgs.runCommand "crewship-key-sweep-check" { } ''
      svc='${agentUnits}/crew-key-sweep.service'
      start='${agentUnits}/crew-key-sweep-start.service'
      timer='${agentUnits}/crew-key-sweep.timer'
      test -e "$svc"
      test -e "$start"
      test -e "$timer"
      grep -q '^Type=oneshot$' "$svc"
      grep -q '^CPUQuota=400%$' "$svc"
      grep -q '^CPUWeight=50$' "$svc"
      grep -q '^TimeoutStartSec=20h$' "$svc"
      grep -q '^Nice=19$' "$svc"
      grep -q '^IOSchedulingClass=best-effort$' "$svc"
      grep -q '^IOSchedulingPriority=7$' "$svc"
      for disk in / /srv/agent/work; do
        grep -qx "IOReadBandwidthMax=$disk 100M" "$svc"
        grep -qx "IOReadIOPSMax=$disk 1000" "$svc"
      done
      grep -q '^Environment="\?GOMAXPROCS=4"\?$' "$svc"
      grep -q '^LimitCORE=0$' "$svc"
      grep -q '^PrivateNetwork=true$' "$svc"
      grep -q '^ProtectHome=read-only$' "$svc"
      grep -q '^ProtectSystem=strict$' "$svc"
      grep -q '^CapabilityBoundingSet=CAP_DAC_READ_SEARCH$' "$svc"
      grep -q '^StateDirectory=crew-key-sweep$' "$svc"
      grep -q '^SyslogIdentifier=crew-key-sweep$' "$svc"
      grep -q '^InaccessiblePaths=-/root/backups-archive$' "$svc"
      grep -q '^InaccessiblePaths=-/home/administrator/ops-secrets$' "$svc"
      grep -q '^InaccessiblePaths=-/opt/secrets$' "$svc"
      grep -Eq '^ExecStart=/nix/store/[^ ]+/bin/python3 -I /nix/store/[^ ]+-crew-key-sweep-lib/crew-key-sweep.py run$' "$svc"
      grep -Eq '^ExecStart=/nix/store/[^ ]+-crew-key-sweep-start$' "$start"
      startStore=$(sed -n 's|^ExecStart=||p' "$start")
      test -x "$startStore"
      grep -q '^export PATH=/nix/store/.*coreutils.*systemd.*bash' "$startStore"
      grep -q '^Type=oneshot$' "$start"
      grep -q '^TimeoutStartSec=2min$' "$start"
      grep -q '^OnCalendar=daily$' "$timer"
      grep -q '^RandomizedDelaySec=1h$' "$timer"
      grep -q '^Persistent=true$' "$timer"
      grep -q '^Unit=crew-key-sweep-start.service$' "$timer"
      test -L '${agentUnits}/system-manager.target.wants/crew-key-sweep.timer'
      test -x '${libPath}/crew-key-sweep.py'
      test -e '${libPath}/crew-key-sweep-excludes'
      test -e '${libPath}/crew-key-sweep-start'
      test -e '${libPath}/excludes.rules'
      test -e '${libPath}/gitleaks.toml'
      test -e '${libPath}/report.tmpl'
      test -e '${libPath}/skip.list'
      grep -q 'ssl/private' '${libPath}/expected.list'
      grep -q 'made-up' '${hostRowLib}/expected.list'
      grep -q 'ssl/private' '${hostRowLib}/expected.list'
      test -L '${libPath}/gitleaks'
      test -x '${libPath}/crew-key-sweep-excludes'
      test -x '${libPath}/crew-key-sweep-start'
      grep -q '^systemctl disable --now crew-key-sweep.timer$' '${undoPath}'
      grep -q '^systemctl daemon-reload$' '${undoPath}'
      test ! -e '${noAgentsUnits}/crew-key-sweep.service'
      test ! -e '${noAgentsUnits}/crew-key-sweep-start.service'
      test ! -e '${noAgentsUnits}/crew-key-sweep.timer'
      test ! -e '${disabledUnits}/crew-key-sweep.service'
      test ! -e '${disabledUnits}/crew-key-sweep-start.service'
      test ! -e '${disabledUnits}/crew-key-sweep.timer'
      test -e '${offlineStaged}/systemd/system/crew-key-sweep.service'
      test -e '${offlineStaged}/systemd/system/crew-key-sweep-start.service'
      test -e '${offlineStaged}/systemd/system/crew-key-sweep.timer'
      test -e '${offlineStaged}/systemd/system/timers.target.wants/crew-key-sweep.timer'
      if ls '${offlineStaged}'/systemd/system/system-manager.target.wants/ 2>/dev/null | grep -q crew-key-sweep; then
        echo "with start_services false crew-key-sweep is wanted by system-manager.target" >&2
        exit 1
      fi
      touch $out
    '';
  sentruxPluginsCheck =
    let
      workerDoc = { infinitary.account = "infworker"; };
      workerCfg = mkSystem workerDoc { };
      workerUnits = workerCfg.config.environment.etc."systemd/system".source;
      workerRules = workerCfg.config.systemd.tmpfiles.rules;
      defaultCfg = mkSystem { } { };
      defaultUnits = defaultCfg.config.environment.etc."systemd/system".source;
      sameUserCfg = mkSystem { infinitary.account = "crew"; } { };
      sameUserUnits = sameUserCfg.config.environment.etc."systemd/system".source;
      noAgentsCfg = mkSystem { profiles.agents = false; infinitary.account = "infworker"; } { };
      noAgentsUnits = noAgentsCfg.config.environment.etc."systemd/system".source;
      disabledCfg = mkSystem workerDoc { crewship.sentruxPlugins.enable = false; };
      disabledUnits = disabledCfg.config.environment.etc."systemd/system".source;
      offlineCfg = mkSystem (workerDoc // { start_services = false; }) { };
      offlineStaged = offlineCfg.config.build.etc.staticEnv;
      assertSync = cond: msg: if cond then true else throw "sentrux-plugins-sync check failed: ${msg}";
      sbinRule = lib.findFirst (r: lib.hasPrefix "L+ /usr/local/sbin/sentrux-plugins-sync - root root - " r) "" workerRules;
      undoRule = lib.findFirst (r: lib.hasPrefix "L+ /usr/local/share/sentrux-plugins-sync/UNDO - root root - " r) "" workerRules;
      sbinPath = lib.removePrefix "L+ /usr/local/sbin/sentrux-plugins-sync - root root - " sbinRule;
      undoPath = lib.removePrefix "L+ /usr/local/share/sentrux-plugins-sync/UNDO - root root - " undoRule;
      fakeBundleV2 = pkgs.runCommand "fake-sentrux-v2" { } ''
        mkdir -p $out/bin $out/share/sentrux/grammars/demo/queries $out/share/sentrux/grammars/demo/grammars
        cp -a ${localPkgs.sentrux}/bin/sentrux $out/bin/sentrux
        printf 'name = "demo"\n' > $out/share/sentrux/grammars/demo/plugin.toml
        printf '\n' > $out/share/sentrux/grammars/demo/queries/tags.scm
        : > $out/share/sentrux/grammars/demo/grammars/linux-x86_64.so
      '';
      evalOk =
        assertSync (workerCfg.config.crewship.sentruxPlugins.enable == true) "separate infinitary.account must enable sync"
        && assertSync (workerCfg.config.crewship.sentruxPlugins.account == "infworker") "account must match infinitary.account"
        && assertSync (workerCfg.config.crewship.sentruxPlugins.profilePath == "/nix/var/nix/profiles/agents-tools") "default profilePath must be agents-tools"
        && assertSync (workerCfg.config.systemd.units ? "sentrux-plugins-sync.service") "worker service missing"
        && assertSync (workerCfg.config.systemd.units ? "sentrux-plugins-sync.path") "worker path unit missing"
        && assertSync (sbinRule != "") "sbin tmpfiles rule missing"
        && assertSync (undoRule != "") "UNDO tmpfiles rule missing"
        && assertSync (defaultCfg.config.crewship.sentruxPlugins.enable == false) "empty infinitary.account must disable sync"
        && assertSync (sameUserCfg.config.crewship.sentruxPlugins.enable == false) "same-user infinitary.account must disable sync"
        && assertSync (noAgentsCfg.config.crewship.sentruxPlugins.enable == false) "non-agents profile must disable sync"
        && assertSync (!(disabledCfg.config.systemd.units ? "sentrux-plugins-sync.service")) "disabled config must not emit service"
        && assertSync (!(disabledCfg.config.systemd.units ? "sentrux-plugins-sync.path")) "disabled config must not emit path"
        && assertSync (!(lib.any (r: lib.hasInfix "sentrux-plugins-sync" r) disabledCfg.config.systemd.tmpfiles.rules)) "disabled config must drop tmpfiles rules";
    in
    assert evalOk;
    pkgs.runCommand "crewship-sentrux-plugins-sync-check" { } ''
      svc='${workerUnits}/sentrux-plugins-sync.service'
      pathu='${workerUnits}/sentrux-plugins-sync.path'
      test -e "$svc"
      test -e "$pathu"
      grep -q '^Type=oneshot$' "$svc"
      grep -q '^User=infworker$' "$svc"
      grep -q '^NoNewPrivileges=true$' "$svc"
      grep -q -- '--account infworker --profile /nix/var/nix/profiles/agents-tools' "$svc"
      grep -q '^PathChanged=/nix/var/nix/profiles/agents-tools$' "$pathu"
      grep -q '^Unit=sentrux-plugins-sync.service$' "$pathu"
      test -L '${workerUnits}/system-manager.target.wants/sentrux-plugins-sync.service'
      test -L '${workerUnits}/system-manager.target.wants/sentrux-plugins-sync.path'
      test -x '${sbinPath}'
      grep -q '^systemctl disable --now sentrux-plugins-sync.path$' '${undoPath}'
      grep -q 'crewship.sentruxPlugins.enable = false' '${undoPath}'
      grep -q '^systemctl daemon-reload$' '${undoPath}'

      test ! -e '${defaultUnits}/sentrux-plugins-sync.service'
      test ! -e '${defaultUnits}/sentrux-plugins-sync.path'
      test ! -e '${sameUserUnits}/sentrux-plugins-sync.service'
      test ! -e '${noAgentsUnits}/sentrux-plugins-sync.service'
      test ! -e '${disabledUnits}/sentrux-plugins-sync.service'
      test ! -e '${disabledUnits}/sentrux-plugins-sync.path'

      test -e '${offlineStaged}/systemd/system/sentrux-plugins-sync.service'
      test -e '${offlineStaged}/systemd/system/sentrux-plugins-sync.path'
      test -e '${offlineStaged}/systemd/system/multi-user.target.wants/sentrux-plugins-sync.service'
      test -e '${offlineStaged}/systemd/system/paths.target.wants/sentrux-plugins-sync.path'
      if ls '${offlineStaged}'/systemd/system/system-manager.target.wants/ 2>/dev/null | grep -q sentrux-plugins-sync; then
        echo "with start_services false sentrux-plugins-sync is wanted by system-manager.target" >&2
        exit 1
      fi

      fake_home="$TMPDIR/home"
      fake_profile="$TMPDIR/agents-tools"
      mkdir -p "$fake_home/.sentrux/plugins/old" "$fake_profile/bin"
      printf 'kept\n' > "$fake_home/.sentrux/plugins/old/marker.txt"
      ln -s '${localPkgs.sentrux}/bin/sentrux' "$fake_profile/bin/sentrux"
      '${sbinPath}' --home "$fake_home" --profile "$fake_profile"
      test "$(readlink "$fake_home/.sentrux/plugins")" = '${localPkgs.sentrux}/share/sentrux/grammars'
      grep -qx 'kept' "$fake_home/.local/state/crewship"/sentrux-plugins-backup-*/plugins/old/marker.txt
      HOME="$fake_home" SENTRUX_SKIP_GRAMMAR_DOWNLOAD=1 DO_NOT_TRACK=1 '${localPkgs.sentrux}/bin/sentrux' plugin list > "$TMPDIR/plugins.txt" 2>&1
      grep -q '^  vlang ' "$TMPDIR/plugins.txt"
      grep -q '^  python ' "$TMPDIR/plugins.txt"

      '${sbinPath}' --home "$fake_home" --profile "$fake_profile"
      test "$(find "$fake_home/.local/state/crewship" -maxdepth 1 -name 'sentrux-plugins-backup-*' | wc -l)" -eq 1

      ln -sfn '${fakeBundleV2}/bin/sentrux' "$fake_profile/bin/sentrux"
      '${sbinPath}' --home "$fake_home" --profile "$fake_profile"
      test "$(readlink "$fake_home/.sentrux/plugins")" = '${fakeBundleV2}/share/sentrux/grammars'
      touch $out
    '';
  blazeCheck =
    let
      defaultUnits = systemConfigs.agent.config.environment.etc."systemd/system".source;
      customCfg = system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { })
          {
            crewship.blaze = {
              home = "/var/lib/infinitary-worker";
              uid = 987;
              group = "infworker";
            };
          }
        ];
      };
      customUnits = customCfg.config.environment.etc."systemd/system".source;
      disabledCfg = system-manager.lib.makeSystemConfig {
        modules = [
          ../system/base.nix
          (host { })
          { crewship.blaze.enable = false; }
        ];
      };
      disabledUnits = disabledCfg.config.environment.etc."systemd/system".source;
      aarch64Eval = evalHost { crewship.host.architecture = "aarch64"; };
      ramMount = "run-infinitary\\x2dblaze\\x2dram.mount";
      assertUnit = cond: msg: if cond then true else throw "blaze check failed: ${msg}";
      evalOk =
        assertUnit (systemConfigs.agent.config.systemd.units ? ${ramMount}) "default blaze RAM backing mount unit missing"
        && assertUnit (lib.hasInfix "ConditionMemory=>=240G" systemConfigs.agent.config.systemd.units.${ramMount}.text) "default blaze RAM mount missing ConditionMemory"
        && assertUnit (lib.hasInfix "size=17G,mode=0700,nosuid,nodev" systemConfigs.agent.config.systemd.units.${ramMount}.text) "default blaze RAM mount options mismatch"
        && assertUnit (systemConfigs.agent.config.systemd.units ? "infinitary-blaze-ram-xfs.service") "default blaze RAM XFS service missing"
        && assertUnit (lib.hasInfix "ConditionMemory=>=240G" systemConfigs.agent.config.systemd.units."infinitary-blaze-ram-xfs.service".text) "default blaze RAM XFS service missing ConditionMemory"
        && assertUnit (lib.hasInfix "RequiresMountsFor=/run/infinitary-blaze-ram" systemConfigs.agent.config.systemd.units."infinitary-blaze-ram-xfs.service".text) "default blaze RAM XFS service missing RequiresMountsFor"
        && assertUnit (lib.hasInfix "-infinitary-blaze-ram-xfs mount /var/cache/infinitary-blaze 1000 crew /run/infinitary-blaze-ram/cache.xfs " systemConfigs.agent.config.systemd.units."infinitary-blaze-ram-xfs.service".text) "default blaze RAM XFS service missing mount helper"
        && assertUnit (lib.hasInfix "User=1000" systemConfigs.agent.config.systemd.units."infinitary-blaze-seed.service".text) "default blaze seed missing User=1000"
        && assertUnit (lib.hasInfix "Environment=HOME=/home/crew" systemConfigs.agent.config.systemd.units."infinitary-blaze-seed.service".text) "default blaze seed missing HOME"
        && assertUnit (lib.hasInfix "infinitary-blaze-seed-toolchain" systemConfigs.agent.config.systemd.units."infinitary-blaze-seed.service".text) "default blaze seed missing toolchain helper"
        && assertUnit (lib.hasInfix "blaze toolchain --json" systemConfigs.agent.config.systemd.units."infinitary-blaze-seed.service".text) "default blaze seed missing offline toolchain check"
        && assertUnit (lib.hasInfix "User=1000" systemConfigs.agent.config.systemd.units."infinitary-blaze-prune.service".text) "default blaze prune missing User=1000"
        && assertUnit (lib.hasInfix "infinitary-blaze-output-guard" systemConfigs.agent.config.systemd.units."infinitary-blaze-prune.service".text) "default blaze prune missing output guard"
        && assertUnit (lib.hasInfix "--max-bytes 34359738368" systemConfigs.agent.config.systemd.units."infinitary-blaze-prune.service".text) "default blaze prune missing output cap"
        && assertUnit (lib.hasInfix "--cache-root /var/cache/infinitary-blaze" systemConfigs.agent.config.systemd.units."infinitary-blaze-prune.service".text) "default blaze prune missing root cache mount"
        && assertUnit (lib.hasInfix "--cache-root /home/crew/.cache/blaze" systemConfigs.agent.config.systemd.units."infinitary-blaze-prune.service".text) "default blaze prune missing cache root"
        && assertUnit (lib.hasInfix "--scan-root /tmp" systemConfigs.agent.config.systemd.units."infinitary-blaze-prune.service".text) "default blaze prune missing /tmp scan root"
        && assertUnit (lib.hasInfix "OnCalendar=minutely" systemConfigs.agent.config.systemd.units."infinitary-blaze-prune.timer".text) "default blaze prune timer missing OnCalendar=minutely"
        && assertUnit (lib.hasInfix "User=987" customCfg.config.systemd.units."infinitary-blaze-seed.service".text) "custom blaze seed missing User=987"
        && assertUnit (lib.hasInfix "Group=infworker" customCfg.config.systemd.units."infinitary-blaze-seed.service".text) "custom blaze seed missing Group=infworker"
        && assertUnit (lib.hasInfix "Environment=HOME=/var/lib/infinitary-worker" customCfg.config.systemd.units."infinitary-blaze-seed.service".text) "custom blaze seed missing custom HOME"
        && assertUnit (lib.hasInfix "User=987" customCfg.config.systemd.units."infinitary-blaze-prune.service".text) "custom blaze prune missing User=987"
        && assertUnit (lib.hasInfix "Environment=HOME=/var/lib/infinitary-worker" customCfg.config.systemd.units."infinitary-blaze-prune.service".text) "custom blaze prune missing custom HOME"
        && assertUnit (!(disabledCfg.config.systemd.units ? ${ramMount})) "disabled config still emits blaze RAM mount"
        && assertUnit (!(disabledCfg.config.systemd.units ? "infinitary-blaze-ram-xfs.service")) "disabled config still emits blaze RAM XFS service"
        && assertUnit (!(disabledCfg.config.systemd.units ? "infinitary-blaze-seed.service")) "disabled config still emits blaze seed service"
        && assertUnit (!(disabledCfg.config.systemd.units ? "infinitary-blaze-prune.service")) "disabled config still emits blaze prune service"
        && assertUnit (!(disabledCfg.config.systemd.units ? "infinitary-blaze-prune.timer")) "disabled config still emits blaze prune timer"
        && assertUnit (!aarch64Eval.config.crewship.blaze.enable) "aarch64 host must default crewship.blaze.enable to false";
    in
    assert evalOk;
    pkgs.runCommand "crewship-blaze-check" { } ''
      # Default agent host: 17 GiB RAM backing tmpfs + 16 GiB XFS reflink loopback mount, offline seed, and minutely output guard.
      mount_file='${defaultUnits}/${ramMount}'
      test -e "$mount_file"
      grep -q 'ConditionMemory=>=240G' "$mount_file"
      grep -q 'What=tmpfs' "$mount_file"
      grep -q 'Where=/run/infinitary-blaze-ram' "$mount_file"
      grep -q 'Type=tmpfs' "$mount_file"
      grep -q 'Options=size=17G,mode=0700,nosuid,nodev' "$mount_file"
      test -L '${defaultUnits}/system-manager.target.wants/${ramMount}'
      test -L '${defaultUnits}/local-fs.target.wants/${ramMount}'

      xfs_svc='${defaultUnits}/infinitary-blaze-ram-xfs.service'
      test -e "$xfs_svc"
      grep -q 'ConditionMemory=>=240G' "$xfs_svc"
      grep -q 'RequiresMountsFor=/run/infinitary-blaze-ram' "$xfs_svc"
      grep -q '^ExecStart=.*-infinitary-blaze-ram-xfs mount /var/cache/infinitary-blaze 1000 crew ' "$xfs_svc"
      grep -q '^ExecStop=.*-infinitary-blaze-ram-xfs unmount /var/cache/infinitary-blaze /run/infinitary-blaze-ram/cache.xfs$' "$xfs_svc"
      test -L '${defaultUnits}/system-manager.target.wants/infinitary-blaze-ram-xfs.service'

      seed_svc='${defaultUnits}/infinitary-blaze-seed.service'
      test -e "$seed_svc"
      grep -q 'After=infinitary-blaze-ram-xfs.service' "$seed_svc"
      grep -q 'User=1000' "$seed_svc"
      grep -q 'NoNewPrivileges=true' "$seed_svc"
      grep -q 'Environment=HOME=/home/crew' "$seed_svc"
      seed_helper=$(sed -n 's/^ExecStartPre=//p' "$seed_svc")
      test -x "$seed_helper"
      grep -q -- 'ln -sfn' "$seed_helper"
      grep -q -- '/var/cache/infinitary-blaze' "$seed_helper"
      grep -q -- 'mountpoint -q' "$seed_helper"
      grep -q -- 'nightly-2026-10-27-x86_64-unknown-linux-gnu' "$seed_helper"
      grep -q -- 'blaze toolchain --json' "$seed_svc"
      test -L '${defaultUnits}/system-manager.target.wants/infinitary-blaze-seed.service'

      prune_svc='${defaultUnits}/infinitary-blaze-prune.service'
      prune_timer='${defaultUnits}/infinitary-blaze-prune.timer'
      test -e "$prune_svc"
      test -e "$prune_timer"
      grep -q 'User=1000' "$prune_svc"
      grep -q 'NoNewPrivileges=true' "$prune_svc"
      grep -q 'Environment=HOME=/home/crew' "$prune_svc"
      grep -q -- 'infinitary-blaze-output-guard' "$prune_svc"
      grep -q -- '--max-bytes 34359738368' "$prune_svc"
      grep -q -- '--max-age-minutes 720' "$prune_svc"
      grep -q -- '--cache-root /var/cache/infinitary-blaze' "$prune_svc"
      grep -q -- '--cache-root /home/crew/.cache/blaze' "$prune_svc"
      grep -q -- '--scan-root /tmp' "$prune_svc"
      grep -q 'OnCalendar=minutely' "$prune_timer"
      grep -q 'AccuracySec=5s' "$prune_timer"
      test -L '${defaultUnits}/system-manager.target.wants/infinitary-blaze-prune.timer'

      # Custom crew-session worker override (uid 987, /var/lib/infinitary-worker).
      grep -q 'User=987' '${customUnits}/infinitary-blaze-seed.service'
      grep -q 'Group=infworker' '${customUnits}/infinitary-blaze-seed.service'
      grep -q 'Environment=HOME=/var/lib/infinitary-worker' '${customUnits}/infinitary-blaze-seed.service'
      grep -q 'User=987' '${customUnits}/infinitary-blaze-prune.service'
      grep -q 'Group=infworker' '${customUnits}/infinitary-blaze-prune.service'
      grep -q 'Environment=HOME=/var/lib/infinitary-worker' '${customUnits}/infinitary-blaze-prune.service'
      grep -q -- '--cache-root /var/lib/infinitary-worker/.cache/blaze' '${customUnits}/infinitary-blaze-prune.service'

      # Disabled omits all five units.
      test ! -e '${disabledUnits}/${ramMount}'
      test ! -e '${disabledUnits}/infinitary-blaze-ram-xfs.service'
      test ! -e '${disabledUnits}/infinitary-blaze-seed.service'
      test ! -e '${disabledUnits}/infinitary-blaze-prune.service'
      test ! -e '${disabledUnits}/infinitary-blaze-prune.timer'
      touch $out
    '';
  blazePatchedCheck =
    assert lib.assertMsg (localPkgs.blaze.offline == localPkgs.blaze-offline)
      "blaze.offline and blaze-offline must share one derivation";
    pkgs.runCommand "crewship-blaze-patched" {
      nativeBuildInputs = [ pkgs.coreutils pkgs.patchelf ];
    } ''
      test -x ${localPkgs.blaze-offline}/libexec/blaze-private-scope
      for binary in ${localPkgs.blaze}/bin/blaze-bin ${localPkgs.blaze}/bin/blaze-engine ${localPkgs.blaze-offline}/libexec/blaze ${localPkgs.blaze-offline}/libexec/blaze-engine; do
        first=$(patchelf --print-needed "$(readlink -f "$binary")" | head -n 1)
        case "$first" in
          */libblaze-ficlone-copy.so) ;;
          *)
            echo "first NEEDED library of $binary is $first" >&2
            exit 1
            ;;
        esac
      done
      mkdir -p "$TMPDIR/home" "$TMPDIR/cache" "$TMPDIR/blaze-home"
      HOME="$TMPDIR/home" XDG_CACHE_HOME="$TMPDIR/cache" BLAZE_HOME="$TMPDIR/blaze-home" ${localPkgs.blaze-offline}/bin/blaze --version > "$TMPDIR/blaze-version"
      version=$(head -n 1 "$TMPDIR/blaze-version")
      case "$version" in
        "blaze 0.20261105.4"*) ;;
        *)
          echo "unexpected blaze version: $version" >&2
          exit 1
          ;;
      esac
      touch $out
    '';
  firstmateIdmapGuardsCheck =
    let
      idmapHomeDoc = {
        profiles = {
          agents = true;
          firstmate = true;
          fleet_guards = true;
          project_databases = true;
        };
        imessage.owner = "+15550000000";
        github_board = { repo = "i098/crewship"; project = 42; };
        gh_replies.account = "octocat";
      };
      idmapVars = {
        crewship.vars = {
          crewship_instagram_dm_operator = "123456";
          crewship_instagram_dm_backend = "graph";
          crewship_instagram_curator_enabled = true;
          crewship_instagram_agent_enabled = true;
        };
      };
      mkIdmapHome = extra: home-manager.lib.homeManagerConfiguration {
        inherit pkgs;
        modules = [ ../home/crew.nix (host idmapHomeDoc) idmapVars extra ];
      };
      idmap4Home = mkIdmapHome { crewship.lockdown.agentUser.firstmateIdmap = true; crewship.lockdown.agentUser.shareProjects = true; };
      idmap3Home = mkIdmapHome { crewship.lockdown.agentUser.firstmateIdmap = true; crewship.lockdown.agentUser.shareProjects = false; };
      idmapOffHome = mkIdmapHome { crewship.lockdown.agentUser.firstmateIdmap = false; };
      idmapNoAgentHome = mkIdmapHome { crewship.lockdown.agentUser.enable = false; crewship.lockdown.agentUser.firstmateIdmap = true; };
      idmap4Sys = mkSystem { profiles.agents = true; profiles.firstmate = true; } {
        crewship.lockdown.agentUser.firstmateIdmap = true;
        crewship.lockdown.agentUser.shareProjects = true;
      };
      idmap3Sys = mkSystem { profiles.agents = true; profiles.firstmate = true; } {
        crewship.lockdown.agentUser.firstmateIdmap = true;
        crewship.lockdown.agentUser.shareProjects = false;
      };
      expectedUnitDirs = {
        "crewship-firstmate-checkout.service" = [ "config" ];
        "crewship-firstmate-config-setup.service" = [ "config" ];
        "fm-main-dead-man-switch.service" = [ "state" ];
        "crewship-gh-replies-register.service" = [ "state" ];
        "github-board.service" = [ "state" "data" ];
        "crewship-project-databases-setup.service" = [ "projects" ];
        "crewship-postgres-env-seed.service" = [ "projects" ];
        "crewship-storage-guard.service" = [ "state" ];
        "crewship-pressure-guard.service" = [ "state" ];
        "fm-imessage@.service" = [ "state" "config" "data" ];
        "fm-imessage-heal@.service" = [ "state" "config" "data" ];
        "instagram-desk.service" = [ "state" ];
        "instagram-dm-listen.service" = [ "state" ];
        "instagram-dm-poll.service" = [ "state" ];
        "instagram-thread-agent.service" = [ "state" ];
        "instagram-graph-refresh.service" = [ "state" ];
        "instagram-reel-curator.service" = [ "state" ];
      };
      unitChecks = {
        four = idmap4Home.config.home-files;
        three = idmap3Home.config.home-files;
        off = idmapOffHome.config.home-files;
        noAgent = idmapNoAgentHome.config.home-files;
      };
      systemMountChecks = ''
        for d in state config data projects; do
          unit="home-crew-Dev-firstmate-$d.mount"
          test -f "${idmap4Sys.config.build.etc.staticEnv}/systemd/system/$unit"
          grep -Fq 'Options=bind,nosuid,nodev,noexec,noatime,nosymfollow,X-mount.idmap=u:999:1000:1 g:986:1000:1' \
            "${idmap4Sys.config.build.etc.staticEnv}/systemd/system/$unit"
        done
        test ! -e "${idmap3Sys.config.build.etc.staticEnv}/systemd/system/home-crew-Dev-firstmate-projects.mount"
      '';
    in
    pkgs.runCommand "crewship-firstmate-idmap-guards-check" { } ''
      set -euo pipefail
      ${pkgs.python3}/bin/python3 - \
        ${lib.escapeShellArg (builtins.toJSON expectedUnitDirs)} \
        ${lib.escapeShellArg "${unitChecks.four}/.config/systemd/user"} \
        ${lib.escapeShellArg "${unitChecks.three}/.config/systemd/user"} \
        ${lib.escapeShellArg "${unitChecks.off}/.config/systemd/user"} \
        ${lib.escapeShellArg "${unitChecks.noAgent}/.config/systemd/user"} <<'PY'
      import json, pathlib, sys

      expected = json.loads(sys.argv[1])
      four_dir, three_dir, off_dir, no_agent_dir = (pathlib.Path(p) for p in sys.argv[2:6])
      fm_home = "/home/crew/Dev/firstmate"

      def exec_pres(unit_path: pathlib.Path) -> list[str]:
          text = unit_path.read_text(encoding="utf-8")
          return [line.lstrip().split("=", 1)[1] for line in text.splitlines() if line.lstrip().startswith("ExecStartPre=")]

      for name, dirs in sorted(expected.items()):
          want = [f"/usr/bin/mountpoint -q -- {fm_home}/{d}" for d in dirs]

          # 4-dir (shareProjects=true): every unit has its exact mountpoint guards.
          four_pres = exec_pres(four_dir / name)
          for w in want:
              assert w in four_pres, f"4-dir {name}: missing {w!r} in {four_pres!r}"

          # fm-imessage@ must run mountpoint guards before selfheal.ts start.
          if name == "fm-imessage@.service":
              selfheal_idx = next(i for i, p in enumerate(four_pres) if "selfheal.ts start" in p)
              for w in want:
                  assert four_pres.index(w) < selfheal_idx, f"{name}: {w!r} after selfheal.ts start"

          # 3-dir (shareProjects=false): projects-only units have no mountpoint guard; others keep theirs.
          three_pres = exec_pres(three_dir / name)
          if dirs == ["projects"]:
              assert not any("mountpoint" in p for p in three_pres), f"3-dir {name}: unexpected guard {three_pres!r}"
          else:
              for w in want:
                  assert w in three_pres, f"3-dir {name}: missing {w!r} in {three_pres!r}"

          # Disabled and agentUser.enable=false must have zero mountpoint guards.
          for label, dpath in (("off", off_dir), ("noAgent", no_agent_dir)):
              pres = exec_pres(dpath / name)
              assert not any("mountpoint" in p for p in pres), f"{label} {name}: unexpected guard {pres!r}"

      print(f"Verified mountpoint guards across {len(expected)} Firstmate user units.")
      PY
      ${systemMountChecks}
      touch $out
    '';
in
{
  inherit systemConfigs homeConfigurations;
  checks = {
    tools-on-path = toolsOnPathCheck;
    guard-env-quoted = guardEnvQuotedCheck;
    bad-host-assertions = badHostCheck;
    rust-ram-disk = rustRamDiskCheck;
    memory-caps = memoryCapsCheck;
    memory-caps-levels = memoryCapsLevelsCheck;
    memory-caps-parity = memoryCapsParityCheck;
    tmp-hardening = tmpHardeningCheck;
    firewall-bounded-check = firewallBoundedCheck;
    native-units-check = nativeUnitsCheck;
    workspace-guard-check = workspaceGuardCheck;
    infinitary-update-right = infinitaryUpdateRightCheck;
    gnu-sha256sum = gnuSha256sumCheck;
    rex-activation-check = rexActivationCheck;
    rex-configured-check = rexConfiguredCheck;
    host-contract = hostContractCheck;
    agent-area = agentAreaCheck;
    imessage-contract = imessageContractCheck;
    token-suggestions-removal = tsRemovalCheck;
    worker-caps = workerCapsCheck;
    home-rollback = rollbackCheck;
    host-module-rules = hostModuleRulesCheck;
    shell-rc-from-programs-bash = shellRcCheck;
    omp-as-pi-finds-omp = ompAsPiCheck;
    tmp-inode-guard = tmpInodeGuardCheck;
    key-sweep = keySweepCheck;
    sentrux-plugins-sync = sentruxPluginsCheck;
    blaze-ram-cache = blazeCheck;
    blaze-patched = blazePatchedCheck;
    firstmate-idmap-guards = firstmateIdmapGuardsCheck;
  } // lib.mapAttrs' (role: _: lib.nameValuePair "golden-${role}" (pkgs.runCommand "golden-${role}" { } ''
    # No firstmate/state file is a home.file link: the Firstmate watcher refuses a symlink check (#1738).
    [ -z "$(find ${homeConfigurations.${role}.config.home-files} -path '*/firstmate/state/*')" ]
    # The home generation a switch activates builds (its home.packages buildEnv fails when two packages carry the
    # same path with different contents).
    test -x ${homeConfigurations.${role}.activationPackage}/activate
    touch $out
  '')) roles;
}
