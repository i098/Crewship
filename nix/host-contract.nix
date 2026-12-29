{ lib }:
rec {
  contractVersion = 1;
  homeFiles = [
    ".config/systemd/user/rex.socket"
    ".config/systemd/user/rex.service"
    ".config/systemd/user/sockets.target.wants/rex.socket"
  ];
  activationStep = "manageUserUnits";
  requiredFacts = [ ];
  requiredFactsByOption = {
    "fleet.memory_caps.enabled" = [ "memtotal_mb" "swaptotal_mb" ];
  };
  defaultOnOptions = [
    "browser_prune.enabled"
    "crewship.blaze.enable"
    "crewship.host.manageProfilePath"
    "crewship.keySweep.enable"
    "crewship.lockdown.agentUser.enable"
    "crewship.lockdown.agentUser.shareProjects"
    "crewship.lockdown.ciJitRunners"
    "crewship.lockdown.firewall.enable"
    "crewship.lockdown.firewall.listenerWatch.enable"
    "crewship.lockdown.packageGuards.enable"
    "crewship.lockdown.privateHomeAndTokens"
    "crewship.lockdown.serviceSandbox"
    "crewship.lockdown.sshd.enable"
    "crewship.lockdown.sysctl"
    "crewship.lockdown.tmpMounts.enable"
    "crewship.lockdown.tmpMounts.tmpEnable"
    "crewship.lockdown.tmpMounts.varTmpEnable"
    "crewship.lockdown.tmpMounts.varTmpNoexec"
    "crewship.rustRamDisk.enable"
    "crewship.tmpInodeGuard.enable"
    "fleet.memory_caps.enabled"
  ];
  localBinNames = [
    "acpx"
    "api-anything"
    "backpass"
    "blaze-bin"
    "btop-bin"
    "bun"
    "bunx"
    "chrome-devtools"
    "chrome-devtools-axi"
    "chrome-devtools-mcp"
    "cloudflared"
    "concord"
    "fallow"
    "forgejo-axi"
    "gh"
    "gh-axi"
    "gws"
    "jj"
    "lavish-axi"
    "no-mistakes"
    "node"
    "npm"
    "npx"
    "nvim"
    "omp"
    "ondine"
    "pyrefly"
    "quota-axi"
    "rtk"
    "runner-up"
    "rustup-init"
    "sccache"
    "sentrux"
    "sgrep"
    "signal-cli"
    "slk"
    "tasks-axi"
    "tla"
    "tla-ts"
    "treehouse"
    "tuios"
    "uv"
    "uvx"
  ];
  problems = config:
    map (f: "missing home file ${f}") (lib.filter (f: !(config.home.file ? ${f})) homeFiles)
    ++ (if !(config.home.activation ? ${activationStep}) then [ "missing activation step ${activationStep}" ]
      else if !(lib.hasInfix "crewship-manage-user-units" config.home.activation.${activationStep}.data)
      then [ "activation step ${activationStep} does not run crewship-manage-user-units" ]
      else [ ]);
}
