# Native home-manager module for the pinned Rex server and its user socket, plus the agent files
# that Ansible writes at run time (scripts/skills.py rules, scripts/instructions.py).
# takeover.sh moves the Ansible copies aside first.
{ lib, cs, ... }:
let
  home = cs.doc.home;
  # blueprint/config/default.yml turns on agents; public_skills and agent_instructions are off unless set.
  on = name: (cs.doc.profiles or { }).${name} or (name == "agents");
  rules = ../../blueprint/rules/public;
  skip = lib.optionals (!on "fleet_browsers") [ "drive-the-browser-yourself.md" "fleet-browser-default-tier.md" ];
  ruleNames = lib.filter (n: lib.hasSuffix ".md" n && n != "README.md" && !lib.elem n skip)
    (lib.attrNames (builtins.readDir rules));
  mode = cs.doc.instructions_mode or "append";
  block = t: if mode == "overwrite" then t else "<!-- crewship:begin -->\n${t}<!-- crewship:end -->\n";
  text = builtins.readFile ../../blueprint/config/AGENTS.md;

  rexPkg = cs.callPkg ../pkgs/rex.nix { };
  rexSocket = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Rex Personal Server Socket
    Documentation=https://superlogical.com

    [Socket]
    ListenStream=%t/rex/server.sock
    SocketMode=0600
    DirectoryMode=0700
    RemoveOnStop=yes

    [Install]
    WantedBy=sockets.target
  '';
  rexService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Rex Personal Server
    Documentation=https://superlogical.com

    [Service]
    Type=notify
    NotifyAccess=main
    Environment=GODEBUG=
    ExecStart=${rexPkg}/bin/rex server run --log-format text
    Restart=on-failure
    RestartSec=5s
    KillMode=mixed
    OOMPolicy=continue
    OOMScoreAdjust=0
    Delegate=yes
    DelegateSubgroup=server
    Environment=REX_CGROUP_DELEGATED=1

    [Install]
    WantedBy=default.target
  '';
in
{
  # rex.socket is always in the expected user units, so install the pinned server for every host.
  home.packages = [ rexPkg ];

  home.file =
  {
    ".config/systemd/user/rex.socket".text = rexSocket;
    ".config/systemd/user/rex.service".text = rexService;
    ".config/systemd/user/sockets.target.wants/rex.socket".source =
      cs.mkLink "rex-socket" "${home}/.config/systemd/user/rex.socket";
  }
  // lib.optionalAttrs (on "public_skills")
    (lib.listToAttrs (map (n: lib.nameValuePair ".omp/agent/rules/${n}" { source = "${rules}/${n}"; }) ruleNames))
  // lib.optionalAttrs (on "agent_instructions" && mode != "skip") {
    ".claude/CLAUDE.md".text = block text;
    ".codex/AGENTS.md".text = block text;
    ".omp/agent/AGENTS.md".text = block "@~/.claude/CLAUDE.md\n";
  };
}
