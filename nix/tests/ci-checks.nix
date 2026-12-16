# Bounded formal checks of the native Nix CI modules (nix/system/ci*.nix, nix/home/ci.nix).
# Evaluated by `nix flake check` against the real system-manager and home-manager modules.
{ pkgs, system-manager, home-manager }:
let
  lib = pkgs.lib;
  ciLib = import ../system/ci-lib.nix { inherit lib; };

  evalSystem = doc: extra: system-manager.lib.makeSystemConfig {
    modules = [
      ../system/base.nix
      ({
        crewship = {
          config = doc;
          facts = { processor_vcpus = 8; memtotal_mb = 16384; distribution_release = "noble"; };
        } // extra;
      })
    ];
  };

  evalHome = doc: extra: home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      ../home/crew.nix
      ({
        crewship = {
          config = doc;
          facts = { processor_vcpus = 8; memtotal_mb = 16384; distribution_release = "noble"; };
        } // extra;
      })
    ];
  };

  # 1. Credential isolation & SCR-581 Fix 3/8 lockdown invariants across a bounded grid of profiles/lockdown.
  fullDoc = {
    profiles = { docker = true; forgejo = true; agents = true; tailscale = true; };
    runner_up = {
      build_gate = true;
      repos = [
        { repo = "i098/crewship"; slots = 2; labels = [ "crewship" ]; }
        { repo = "i098/stargazing"; slots = 1; labels = [ "stargazing" ]; }
      ];
    };
    cloudflare_runner = {
      repos = [ { repo = "i098/crewship"; label = "cf-crewship"; } ];
    };
  };

  fullSys = (evalSystem fullDoc { }).config;
  fullHome = (evalHome fullDoc { }).config;

  # Repo-removal switch check: drop i098/stargazing and verify its unit, config, and ci-* user disappear.
  reducedDoc = fullDoc // {
    runner_up = fullDoc.runner_up // {
      repos = [ { repo = "i098/crewship"; slots = 2; labels = [ "crewship" ]; } ];
    };
  };
  reducedSys = (evalSystem reducedDoc { }).config;

  # Opt-out lockdown check: ciJitRunners = false, serviceSandbox = false still evaluates cleanly.
  optOutSys = (evalSystem fullDoc {
    lockdown = { ciJitRunners = false; serviceSandbox = false; };
  }).config;

  requiredSandboxKeys = [
    "NoNewPrivileges" "ProtectSystem" "ProtectHome" "PrivateTmp" "PrivateDevices"
    "ProtectKernelTunables" "ProtectKernelModules" "ProtectControlGroups"
    "RestrictNamespaces" "RestrictAddressFamilies" "LockPersonality"
    "SystemCallFilter" "CapabilityBoundingSet"
  ];
  privilegedGroups = [ "sudo" "admin" "docker" "lxd" ];

  sandboxedServiceNames = [
    "runner-up-i098-crewship"
    "runner-up-i098-stargazing"
    "forgejo"
    "forgejo-dump"
    "cf-runner-dispatch"
  ];

  credentialServiceNames = [
    "runner-up-i098-crewship"
    "runner-up-i098-stargazing"
    "forgejo"
    "forgejo-init-admin"
    "forgejo-init-no-mistakes-token"
    "forgejo-dump"
    "cf-runner-dispatch"
  ];

  hasNoEnvFile = svc: !(svc.serviceConfig ? EnvironmentFile);
  hasEncryptedCreds = svc:
    (svc.serviceConfig ? LoadCredentialEncrypted)
    && (builtins.length svc.serviceConfig.LoadCredentialEncrypted > 0)
    && builtins.all (c: lib.hasInfix "/etc/credstore.encrypted/" c) svc.serviceConfig.LoadCredentialEncrypted;

  hasFullSandbox = svc:
    builtins.all (k: svc.serviceConfig ? ${k}) requiredSandboxKeys
    && svc.serviceConfig.NoNewPrivileges == true
    && svc.serviceConfig.ProtectSystem == "strict"
    && svc.serviceConfig.ProtectHome == true
    && svc.serviceConfig.CapabilityBoundingSet == "";

  ciAndSvcUsers = [ "ci-i098-crewship" "ci-i098-stargazing" "svc-forgejo" "svc-cf-runner" ];

  userIsUnprivileged = name:
    let u = fullSys.users.users.${name};
    in (u.isSystemUser or false) == true
      && (u.shell or "") == "/usr/sbin/nologin"
      && builtins.all (g: !(builtins.elem g (u.extraGroups or [ ]))) privilegedGroups;

  # 2. Assertion rejection tests: every invalid runner_up / cloudflare_runner config must fail at least one assertion.
  failedAssertions = doc: facts:
    let
      on = name: (doc.profiles or { }).${name} or false;
      ru = ciLib.mkRunnerUp {
        inherit doc facts;
        lockdown = { ciJitRunners = true; serviceSandbox = true; encryptedCredentialsDir = "/etc/credstore.encrypted"; };
      };
      all = ciLib.runnerUpAssertions { inherit doc on ru facts; }
        ++ ciLib.cloudflareRunnerAssertions { inherit doc; };
    in
    builtins.filter (a: !a.assertion) all;

  baseFacts = { processor_vcpus = 8; memtotal_mb = 16384; distribution = "Ubuntu"; distribution_version = "24.04"; };

  invalidCases = [
    { name = "runner-up-no-docker"; doc = { profiles.docker = false; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "x" ]; } ]; }; facts = baseFacts; }
    { name = "runner-up-empty-repos"; doc = { profiles.docker = true; runner_up.repos = [ ]; }; facts = baseFacts; }
    { name = "runner-up-traversal"; doc = { profiles.docker = true; runner_up = { data_dir = "/tmp/../etc"; repos = [ { repo = "a/b"; slots = 1; labels = [ "x" ]; } ]; }; }; facts = baseFacts; }
    { name = "runner-up-dup-repo"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "x" ]; } { repo = "A/B"; slots = 1; labels = [ "y" ]; } ]; }; facts = baseFacts; }
    { name = "runner-up-dup-instance"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b-c"; slots = 1; labels = [ "x" ]; } { repo = "a/b_c"; slots = 1; labels = [ "y" ]; } ]; }; facts = baseFacts; }
    { name = "runner-up-reserved-only"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "self-hosted" "linux" ]; } ]; }; facts = baseFacts; }
    { name = "runner-up-hosted-label"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "ubuntu-latest" ]; } ]; }; facts = baseFacts; }
    { name = "runner-up-mixed-dind"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; name = "p1"; slots = 1; labels = [ "ci" ]; } { repo = "a/b"; name = "p2"; slots = 1; labels = [ "ci" ]; docker = "dind"; } ]; }; facts = baseFacts; }
    { name = "runner-up-bad-docker-mode"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; docker = "rootless"; } ]; }; facts = baseFacts; }
    { name = "runner-up-local-machine"; doc = { profiles.docker = true; runner_up = { repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; machines = [ { name = "local"; ssh = [ "h" ]; cores = 2; memory_gb = 4; } ]; }; }; facts = baseFacts; }
    { name = "runner-up-low-build-gate"; doc = { profiles.docker = true; runner_up = { build_gate = true; build_gate_slots = 1; total_slots = 2; repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; }; }; facts = baseFacts; }
    { name = "runner-up-dind-on-2604"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; docker = "dind"; } ]; }; facts = baseFacts // { distribution_version = "26.04"; }; }
    { name = "cf-empty-repos"; doc = { cloudflare_runner.repos = [ ]; }; facts = baseFacts; }
    { name = "cf-dup-repo"; doc = { cloudflare_runner.repos = [ { repo = "a/b"; label = "l1"; } { repo = "A/B"; label = "l2"; } ]; }; facts = baseFacts; }
    { name = "cf-reserved-label"; doc = { cloudflare_runner.repos = [ { repo = "a/b"; label = "linux"; } ]; }; facts = baseFacts; }
    { name = "cf-hosted-label"; doc = { cloudflare_runner.repos = [ { repo = "a/b"; label = "ubuntu-24.04"; } ]; }; facts = baseFacts; }
    { name = "cf-traversal"; doc = { cloudflare_runner = { credentials_file = "/tmp/../secret"; repos = [ { repo = "a/b"; label = "cf"; } ]; }; }; facts = baseFacts; }
  ];

  dropInText = fullHome.home.file.".config/systemd/user/no-mistakes-daemon-.service.d/forgejo.conf".text;
  appIniText = fullSys.environment.etc."crewship/forgejo/app.ini".text;
  cfConfigText = fullSys.environment.etc."crewship/cf-runner/config.json".text;

  checks = [
    {
      name = "valid-full-doc-assertions-pass";
      ok = (failedAssertions fullDoc baseFacts) == [ ];
    }
    {
      name = "all-invalid-configs-rejected";
      ok = builtins.all (c: (failedAssertions c.doc c.facts) != [ ]) invalidCases;
    }
    {
      name = "all-ci-services-use-encrypted-credentials-no-env-file";
      ok = builtins.all (n:
        (fullSys.systemd.services ? ${n})
        && hasEncryptedCreds fullSys.systemd.services.${n}
        && hasNoEnvFile fullSys.systemd.services.${n}
      ) credentialServiceNames;
    }
    {
      name = "all-ci-services-carry-full-fix8-sandbox";
      ok = builtins.all (n:
        (fullSys.systemd.services ? ${n})
        && hasFullSandbox fullSys.systemd.services.${n}
      ) sandboxedServiceNames;
    }
    {
      name = "all-ci-and-svc-users-unprivileged";
      ok = builtins.all userIsUnprivileged ciAndSvcUsers;
    }
    {
      name = "docker-service-present-and-no-implicit-docker-group";
      ok = (fullSys.systemd.services ? docker)
        && (fullSys.environment.etc ? "docker/daemon.json")
        && !(builtins.elem "docker" (fullSys.users.users.crew.extraGroups or [ ]));
    }
    {
      name = "forgejo-one-time-init-units-and-clean-app-ini";
      ok = (fullSys.systemd.services ? forgejo-init-secrets)
        && (fullSys.systemd.services ? forgejo-init-admin)
        && (fullSys.systemd.services ? forgejo-init-no-mistakes-token)
        && !(lib.hasInfix "SECRET_KEY =" appIniText)
        && !(lib.hasInfix "INTERNAL_TOKEN =" appIniText)
        && !(lib.hasInfix "JWT_SECRET =" appIniText);
    }
    {
      name = "no-mistakes-dropin-uses-encrypted-cred-not-envfile";
      ok = lib.hasInfix "LoadCredentialEncrypted=forgejo-token:/etc/credstore.encrypted/forgejo-no-mistakes-token.cred" dropInText
        && !(lib.hasInfix "EnvironmentFile" dropInText);
    }
    {
      name = "cf-runner-config-has-no-plaintext-credentials-file";
      ok = (builtins.fromJSON (builtins.unsafeDiscardStringContext cfConfigText)).credentials_file == null;
    }
    {
      name = "repo-removal-drops-unit-config-and-ci-user";
      ok = (fullSys.systemd.services ? runner-up-i098-stargazing)
        && !(reducedSys.systemd.services ? runner-up-i098-stargazing)
        && !(reducedSys.environment.etc ? "crewship/runner-up/i098-stargazing.json")
        && !(reducedSys.users.users ? "ci-i098-stargazing")
        && (reducedSys.systemd.services ? runner-up-i098-crewship);
    }
    {
      name = "lockdown-opt-out-evaluates";
      ok = !(optOutSys.users.users ? "svc-forgejo")
        && !(optOutSys.users.users ? "ci-i098-crewship")
        && (optOutSys.systemd.services ? forgejo);
    }
  ];

  failures = builtins.filter (c: !c.ok) checks;
in
{
  ci-invariants =
    if failures != [ ] then
      throw "CI Nix invariant checks failed: ${lib.concatStringsSep ", " (map (f: f.name) failures)}"
    else
      pkgs.runCommand "crewship-ci-invariants" { } ''
        printf '%s\n' ${lib.escapeShellArgs (map (c: "PASS ${c.name}") checks)} > $out
      '';
}
