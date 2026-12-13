# Golden roles: the system and home configs of two example hosts, and a check that their unit list and
# /etc tree (nix/tests/golden.py) equal nix/tests/golden/<role>. The container proof runs the same
# listing with --live on a switched host. These roles are test fixtures with fake release pins and facts:
# never a host's config, and never pushed to the cache.
{ pkgs, system-manager, home-manager }:
let
  lib = pkgs.lib;
  # Pinned releases stand in for the run-time `crewship_latest` lookup.
  latest = {
    herdr.version = "0.5.1";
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
in
{
  inherit systemConfigs homeConfigurations;
  checks = lib.mapAttrs' (role: _: lib.nameValuePair "golden-${role}" (pkgs.runCommand "golden-${role}" { } ''
    ${pkgs.python3}/bin/python3 ${./golden.py} ${systemConfigs.${role}.config.crewship.rendered} \
      ${homeConfigurations.${role}.config.crewship.rendered} > listing
    diff -u ${./golden + "/${role}"} listing
    # Every rendered JSON config parses (a template header once leaked into the runner-up config, #1727).
    find ${homeConfigurations.${role}.config.crewship.rendered} -name '*.json' -exec ${pkgs.jq}/bin/jq empty {} +
    # No firstmate/state file is a home.file link: the Firstmate watcher refuses a symlink check (#1738).
    [ -z "$(find ${homeConfigurations.${role}.config.home-files} -path '*/firstmate/state/*')" ]
    ${lib.optionalString (roles.${role}.profiles.agents or true) ''
      # Run the real profile activation in a throwaway home, without starting the user manager.
      test -x ${homeConfigurations.${role}.config.home-files}/.local/bin/crewship-omp-profile
      export HOME="$TMPDIR/home"
      run() { "$@"; }
      seed() {
        ${homeConfigurations.${role}.config.home.activation.seedOmpProfile.data}
      }
      seed
      for file in config.yml models.yml lsp.json; do
        test -s "$HOME/.omp/agent/$file"
        test ! -L "$HOME/.omp/agent/$file"
        echo "custom-$file" > "$HOME/.omp/agent/$file"
      done
      seed
      for file in config.yml models.yml lsp.json; do
        grep -Fx "custom-$file" "$HOME/.omp/agent/$file"
      done
      mv "$HOME/.omp" "$HOME/relocated"
      ln -s relocated "$HOME/.omp"
      seed
      grep -Fx "custom-config.yml" "$HOME/relocated/agent/config.yml"
    ''}
    touch $out
  '')) roles;
}
