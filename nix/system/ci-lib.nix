# Pure Nix helpers and assertions for the CI area (runner-up, Docker, Forgejo, cloudflare-runner)
# and SCR-581 lockdown fixes 1, 3, and 8.
{ lib }:
let
  reservedLabels = [ "self-hosted" "linux" "windows" "macos" "x64" "arm64" "arm" "x86" ];
  hostedPrefixes = [ "ubuntu-" "windows-" "macos-" ];

  slugify = s:
    let
      parts = builtins.filter (x: builtins.isString x && x != "")
        (builtins.split "[^a-z0-9]+" (lib.toLower s));
    in
    lib.concatStringsSep "-" parts;

  hasTraversal = p:
    builtins.isString p && builtins.elem ".." (lib.splitString "/" p);

  isHostedLabel = label:
    let low = lib.toLower label;
    in builtins.any (prefix: lib.hasPrefix prefix low) hostedPrefixes;

  isReservedLabel = label:
    builtins.elem (lib.toLower label) reservedLabels;

  # SCR-581 fix 8 systemd sandbox block shared by svc-* and ci-* units.
  sandboxBlock =
    { user
    , group ? user
    , stateDir ? null
    , stateDirMode ? "0700"
    , readWritePaths ? [ ]
    , extraServiceConfig ? { }
    }:
    {
      User = user;
      Group = group;
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictNamespaces = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];
      LockPersonality = true;
      SystemCallFilter = [ "@system-service" ];
      CapabilityBoundingSet = "";
    }
    # systemd sets StateDirectoryMode (default 0755) on the folder at every start, over the tmpfiles mode.
    // lib.optionalAttrs (stateDir != null) { StateDirectory = stateDir; StateDirectoryMode = stateDirMode; }
    // lib.optionalAttrs (readWritePaths != [ ]) { ReadWritePaths = readWritePaths; }
    // extraServiceConfig;

  # Compute derived runner-up configuration matching blueprint/ansible/group_vars/all/runner_up.yml.
  mkRunnerUp = { doc, facts, lockdown, vars ? { }, overrides ? { } }:
    let
      ru = doc.runner_up or { };
      repos = ru.repos or [ ];
      vcpus = facts.processor_vcpus or 2;
      memTotalMb = facts.memtotal_mb or 4096;
      jobCpus = ru.job_cpus or 4;
      jobMemoryGb = ru.job_memory_gb or 8;
      slotsSetting = ru.total_slots or "auto";
      autoSlots = lib.max 1 (lib.min (vcpus / (2 * jobCpus)) (memTotalMb / (2048 * jobMemoryGb)));
      totalSlots = if slotsSetting == "auto" then autoSlots else slotsSetting;
      dataDir = ru.data_dir or "";
      stateBaseDir =
        if (vars.crewship_runner_up_state_dir or "") != "" then vars.crewship_runner_up_state_dir
        else if dataDir != "" then "${dataDir}/runner-up"
        else "/var/lib/runner-up";
      sharedCache =
        (if dataDir != "" then dataDir else "/var/cache/runner-up") + "/ci-shared-cache";
      guardPath = if dataDir != "" then dataDir else doc.home;
      repoNames = lib.unique (map (e: lib.toLower e.repo) repos);
      instances = map slugify repoNames;
      repoPairs = lib.zipLists repoNames instances;
      entrySlugs = map (e: slugify (if (e.name or "") != "" then e.name else e.repo)) repos;
      dindRepos = lib.unique (map (e: lib.toLower e.repo)
        (builtins.filter (e: (e.docker or "") == "dind") repos));
      hasDind = dindRepos != [ ];
      machinesRepo = lib.toLower (
        if (ru.machines_repo or "") != "" then ru.machines_repo
        else if repoNames != [ ] then builtins.head repoNames
        else ""
      );
      buildGate = ru.build_gate or false;
      buildGateSlots = ru.build_gate_slots or (totalSlots + builtins.length repos);
      buildGateWorkerSlots = ru.build_gate_worker_slots or 4;
      image = "crewship-ci-runner:latest";
      dindImage = "crewship-ci-runner-dind:latest";
      cpuShare = ru.cpu_share or 50;
      cpuQuota = "${toString (vcpus * cpuShare)}%";

      mkRepoConfig = repoName: instance:
        let
          allSlots = lib.foldl' (acc: e: acc + e.slots) 0 repos;
          repoEntries = builtins.filter (e: lib.toLower e.repo == repoName) repos;
          repoSlots = lib.foldl' (acc: e: acc + e.slots) 0 repoEntries;
          total = lib.max 1 (if allSlots > 0 then (totalSlots * repoSlots) / allSlots else 1);
          memoryMb = jobMemoryGb * 1024;
          entryPoolLabels = e: builtins.filter (l: !isReservedLabel l) e.labels;
          poolLabels = lib.unique (lib.concatMap entryPoolLabels repoEntries);
          pools = map (label: { inherit label; }) poolLabels;
          remotePools = lib.unique (lib.concatMap
            (e: if (e.docker or "") != "dind" then entryPoolLabels e else [ ])
            repoEntries);
          places = lib.concatMap (e:
            let
              slug = slugify (if (e.name or "") != "" then e.name else e.repo);
              ePools = entryPoolLabels e;
              img = if (e.docker or "") == "dind" then dindImage else image;
            in
            map (n: {
              id = "${slug}-${toString n}";
              provider = "docker";
              pools = ePools;
              cores = jobCpus;
              memoryMB = memoryMb;
              image = img;
            }) (lib.range 1 e.slots)
          ) repoEntries;
          localMachine = {
            name = "local";
            cores = total * jobCpus;
            memoryMB = total * memoryMb;
            inherit places;
          };
          remoteMachines = lib.optionals (repoName == machinesRepo && remotePools != [ ]) (
            map (m:
              let
                mSlots = m.slots or 1;
                mCpus = m.job_cpus or jobCpus;
                mMemMb = (m.job_memory_gb or jobMemoryGb) * 1024;
                mPlaces = map (n: {
                  id = "${m.name}-${toString n}";
                  provider = m.provider or "docker";
                  pools = remotePools;
                  cores = mCpus;
                  memoryMB = mMemMb;
                } // lib.optionalAttrs (m ? image) { image = m.image; }) (lib.range 1 mSlots);
              in
              {
                name = m.name;
                ssh = m.ssh;
                cores = m.cores;
                memoryMB = m.memory_gb * 1024;
                places = mPlaces;
              } // lib.optionalAttrs (m ? agent) { agent = m.agent; }
            ) (ru.machines or [ ])
          );
          baseConfig = {
            stateDir = "${stateBaseDir}/${instance}";
            github.repos = [ repoName ];
            inherit pools;
            machines = [ localMachine ] ++ remoteMachines;
            logKeepDays = 7;
          };
          overrideFn = overrides.${instance} or (cfg: cfg);
          overridden = overrideFn baseConfig;
          injectSshCred = m:
            if (m ? ssh) && !(builtins.elem "-i" m.ssh) then
              m // {
                ssh = m.ssh ++ [
                  "-i" "/run/credentials/runner-up-${instance}.service/ssh-key"
                  "-o" "UserKnownHostsFile=/etc/crewship/runner-up/known_hosts"
                ];
              }
            else
              m;
        in
        overridden // {
          machines = map injectSshCred (overridden.machines or [ ]);
        };
    in
    {
      enabled = doc ? runner_up;
      raw = ru;
      inherit repos repoNames instances repoPairs entrySlugs dindRepos hasDind
        totalSlots jobCpus jobMemoryGb dataDir stateBaseDir sharedCache guardPath
        machinesRepo buildGate buildGateSlots buildGateWorkerSlots image dindImage
        cpuQuota mkRepoConfig;
      cpuWeight = ru.cpu_weight or 20;
      ioWeight = ru.io_weight or 20;
      nice = ru.nice or 10;
      memoryMax = ru.memory_max or "50%";
      ioWriteDevice = ru.io_write_device or "";
      ioWriteMb = ru.io_write_mb or 120;
      ioWriteIops = ru.io_write_iops or 600;
      diskMaxGb = ru.disk_max_gb or 50;
      pausePct = ru.pause_pct or 80;
      resumePct = ru.resume_pct or 75;
      jobGb = ru.job_gb or 30;
      ioHeavy = ru.io_heavy or [ ];
      cacheMaxGb = ru.cache_max_gb or 20;
      slice = "runnerup.slice";
      imageTimeout = 3600;
    };

  # Nix assertions matching validate_runner_up, validate_runner_up_pools,
  # validate_runner_up_apply (scripts/ship.py), and tasks/runner_up.yml asserts.
  runnerUpAssertions = { doc, on, ru, facts, overrides ? { }, knownHosts ? "" }:
    let
      repos = ru.repos;
      unknownOverrides = builtins.filter (k: !(builtins.elem k ru.instances)) (builtins.attrNames overrides);
      poolPairs = lib.concatMap (e:
        let
          pools = builtins.filter (l: !isReservedLabel l) e.labels;
          mode = e.docker or "plain";
        in
        map (l: {
          key = "${lib.toLower e.repo}::${lib.toLower l}";
          repo = e.repo;
          label = l;
          inherit mode;
        }) pools
      ) repos;
      groupedPools = builtins.groupBy (p: p.key) poolPairs;
      mixedPools = lib.filterAttrs (_: items:
        builtins.length (lib.unique (map (i: i.mode) items)) > 1
      ) groupedPools;
      machineNames = map (m: m.name) (ru.raw.machines or [ ]);
      dist = lib.toLower (facts.distribution or "ubuntu");
      distVer = facts.distribution_version or (
        if (facts.distribution_release or "noble") == "resolute" then "26.04" else "24.04"
      );
    in
    lib.optionals ru.enabled ([
      {
        assertion = on "docker";
        message = "runner_up requires the docker profile (crewship.config.profiles.docker = true)";
      }
      {
        assertion = !hasTraversal ru.dataDir;
        message = "runner_up.data_dir must not traverse; give a plain path";
      }
      {
        assertion = repos != [ ];
        message = "runner_up needs repos: the repositories it runs jobs for";
      }
      {
        assertion = builtins.length (lib.unique ru.entrySlugs) == builtins.length ru.entrySlugs;
        message = "runner_up.repos names a repository twice (or two that share a slot name)";
      }
      {
        assertion = builtins.length (lib.unique ru.instances) == builtins.length ru.instances;
        message = "Two repositories map to one runner-up instance name";
      }
      {
        assertion = builtins.all (e: !(e ? docker) || e.docker == "dind") repos;
        message = "runner_up.repos[].docker must be \"dind\" when set";
      }
      {
        assertion = builtins.length (lib.unique machineNames) == builtins.length machineNames
          && !(builtins.elem "local" machineNames);
        message = "runner_up.machines names must be unique and not `local`";
      }
      {
        assertion = !ru.buildGate || ru.buildGateSlots >= (ru.totalSlots + builtins.length repos);
        message = "build_gate_slots is below runner_up total_slots plus one per repos entry; build-gate would starve placed runners";
      }
      {
        assertion = ru.ioWriteDevice == "" || (lib.hasPrefix "/" ru.ioWriteDevice && !hasTraversal ru.ioWriteDevice);
        message = "runner_up.io_write_device must be an absolute path without traversal";
      }
      {
        assertion = ru.ioWriteMb >= 1 && ru.ioWriteIops >= 1;
        message = "runner_up.io_write_mb and io_write_iops must be positive integers";
      }
      {
        assertion = !ru.hasDind || (dist == "ubuntu" && distVer == "24.04");
        message = "runner_up Docker-in-Docker requires Ubuntu 24.04 with Sysbox";
      }
      {
        assertion = unknownOverrides == [ ];
        message = "crewship.ci.runnerUpOverrides names unknown repository instance(s): ${lib.concatStringsSep ", " unknownOverrides}";
      }
      {
        assertion = (ru.raw.machines or [ ]) == [ ] || lib.trim knownHosts != "";
        message = "runner_up.machines requires crewship.ci.runnerUpKnownHosts (SSH host public keys for /etc/crewship/runner-up/known_hosts)";
      }
    ]
    ++ map (e:
      let pools = builtins.filter (l: !isReservedLabel l) e.labels;
      in {
        assertion = pools != [ ];
        message = "${e.repo}: runner-up needs a label besides ${lib.concatStringsSep ", " reservedLabels} for its pool";
      }
    ) repos
    ++ lib.concatMap (e:
      let pools = builtins.filter (l: !isReservedLabel l) e.labels;
      in map (label: {
        assertion = !isHostedLabel label;
        message = "${e.repo}: label ${label} looks like a GitHub-hosted runner";
      }) pools
    ) repos
    ++ lib.mapAttrsToList (_: items:
      let first = builtins.head items;
      in {
        assertion = false;
        message = "${first.repo}: pool ${first.label} serves both plain and Docker-in-Docker places";
      }
    ) mixedPools);

  # Nix assertions matching validate_cloudflare_runner (scripts/ship.py).
  cloudflareRunnerAssertions = { doc, kvzKnownHosts ? "" }:
    let
      enabled = doc ? cloudflare_runner;
      cf = doc.cloudflare_runner or { };
      repos = cf.repos or [ ];
      repoNames = map (e: lib.toLower e.repo) repos;
      credFile = cf.credentials_file or "";
      hasKvz = builtins.any (e: e ? kvz) repos;
    in
    lib.optionals enabled ([
      {
        assertion = repos != [ ];
        message = "cloudflare_runner.repos must not be empty";
      }
      {
        assertion = !hasTraversal credFile;
        message = "cloudflare_runner.credentials_file must not traverse; give a plain path";
      }
      {
        assertion = builtins.length (lib.unique repoNames) == builtins.length repoNames;
        message = "cloudflare_runner.repos names a repository twice";
      }
      {
        assertion = (cf.max_instances or 4) >= 1 && (cf.poll_seconds or 60) >= 5;
        message = "cloudflare_runner max_instances must be >= 1 and poll_seconds >= 5";
      }
      {
        assertion = !hasKvz || lib.trim kvzKnownHosts != "";
        message = "cloudflare_runner.repos[].kvz requires crewship.ci.cfRunnerKvzKnownHosts (SSH host public keys for /etc/crewship/cf-runner/known_hosts)";
      }
    ]
    ++ map (e: {
      assertion = !(isReservedLabel e.label) && !(isHostedLabel e.label);
      message = "${e.repo}: label ${e.label} is a label every runner has or a GitHub-hosted one; give a label of its own";
    }) repos);
in
{
  inherit reservedLabels hostedPrefixes slugify hasTraversal isHostedLabel isReservedLabel
    sandboxBlock mkRunnerUp runnerUpAssertions cloudflareRunnerAssertions;
}
