# CI area shared options, ported task declarations, and build-time assertions.
# Imported by nix/system/host.nix (both system-manager and home-manager).
# System-manager units/users live in nix/system/ci-system.nix; home-manager files live in nix/home/ci.nix.
{ lib, config, cs, ... }:
let
  inherit (lib) mkOption types;
  ciLib = import ./ci-lib.nix { inherit lib; };
  ru = ciLib.mkRunnerUp {
    inherit (cs) doc lockdown;
    facts = config.crewship.facts;
    vars = config.crewship.vars;
    overrides = config.crewship.ci.runnerUpOverrides;
  };
in
{
  options.crewship.ci = {
    dockerGroupUsers = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = "Explicit opt-in list of users granted docker group membership (equivalent to root).";
    };
    dockerDaemonSettings = mkOption {
      type = types.attrsOf types.anything;
      default = { };
      description = "Extra /etc/docker/daemon.json keys merged alongside init, live-restore, and data-root (e.g. sysbox-runc runtime).";
    };
    runnerUpOverrides = mkOption {
      type = types.attrsOf (types.functionTo (types.attrsOf types.anything));
      default = { };
      description = "Per-repository transform functions applied to generated runner-up JSON configs (keyed by instance slug).";
    };
    runnerUpKnownHosts = mkOption {
      type = types.lines;
      default = "";
      description = "SSH public host keys for remote runner_up.machines, written to /etc/crewship/runner-up/known_hosts.";
    };
    forgejoPort = mkOption {
      type = types.port;
      default = 20250;
      description = "Loopback HTTP port for Forgejo (and HTTPS port when published with tailscale serve).";
    };
    forgejoRootUrl = mkOption {
      type = types.str;
      default = "http://127.0.0.1:${toString config.crewship.ci.forgejoPort}/";
      description = "External ROOT_URL written to Forgejo app.ini and passed as FORGEJO_BASE_URL to no-mistakes.";
    };
    forgejoDumpKeep = mkOption {
      type = types.ints.positive;
      default = 7;
      description = "Number of nightly Forgejo dumps to retain.";
    };
    forgejoTailscaleServe = mkOption {
      type = types.bool;
      default = false;
      description = "Publish Forgejo on the tailnet over HTTPS via tailscale serve when Tailscale is enabled.";
    };
    forgejoGithubPushCred = mkOption {
      type = types.nullOr types.str;
      default = null;
      description = "Optional encrypted credential path for forgejo-github-push HTTPS authentication to GitHub.";
    };
    cfRunnerKvzSshCred = mkOption {
      type = types.nullOr types.str;
      default = null;
      description = "Optional encrypted credential path for kvz cluster SSH key used by cf-runner-dispatch.";
    };
    cfRunnerKvzKnownHosts = mkOption {
      type = types.lines;
      default = "";
      description = "SSH public host keys for kvz cluster hosts used by cf-runner-dispatch, written to /etc/crewship/cf-runner/known_hosts.";
    };
  };

  # Stop nix/render.py from reading the 5 CI task files; they stay on disk for ship.sh launch.
  config.crewship.ported = [
    "ci_pool_retired.yml"
    "retire_dispatcher.yml"
    "runner_up.yml"
    "cloudflare_runner.yml"
    "docker.yml"
    "forgejo.yml"
  ];

  config.assertions =
    ciLib.runnerUpAssertions {
      inherit (cs) doc on;
      inherit ru;
      facts = config.crewship.facts;
      overrides = config.crewship.ci.runnerUpOverrides;
      knownHosts = config.crewship.ci.runnerUpKnownHosts;
    }
    ++ ciLib.cloudflareRunnerAssertions {
      inherit (cs) doc;
      kvzKnownHosts = config.crewship.ci.cfRunnerKvzKnownHosts;
    };
}
