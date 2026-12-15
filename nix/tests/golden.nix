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
in
{
  inherit systemConfigs homeConfigurations;
  checks = {
    bad-host-assertions = badHostCheck;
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
