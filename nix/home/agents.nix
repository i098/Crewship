# The agent files that Ansible writes at run time (scripts/skills.py rules, scripts/instructions.py), as
# home.file entries: a fresh agent session reads its rules and global instructions from the Nix home.
# Same conditions and text as agents.yml: public_skills gives the public omp rules (without the two browser
# rules when fleet_browsers is off); agent_instructions gives the instructions in the instructions_mode form
# that an account without its own text gets. takeover.sh moves the Ansible copies aside first.
{ lib, cs, ... }:
let
  # blueprint/config/default.yml turns on agents; public_skills and agent_instructions are off unless set.
  on = name: (cs.doc.profiles or { }).${name} or (name == "agents");
  rules = ../../blueprint/rules/public;
  skip = lib.optionals (!on "fleet_browsers") [ "drive-the-browser-yourself.md" "fleet-browser-default-tier.md" ];
  ruleNames = lib.filter (n: lib.hasSuffix ".md" n && n != "README.md" && !lib.elem n skip)
    (lib.attrNames (builtins.readDir rules));
  mode = cs.doc.instructions_mode or "append";
  block = t: if mode == "overwrite" then t else "<!-- crewship:begin -->\n${t}<!-- crewship:end -->\n";
  text = builtins.readFile ../../blueprint/config/AGENTS.md;
  # agents.yml runs `rtk init -g` (it writes ~/.claude/RTK.md) before the instructions on an agents host.
  rtk = lib.optionalString (on "agents") "\n@RTK.md\n";
in
{
  home.file = lib.optionalAttrs (on "public_skills")
    (lib.listToAttrs (map (n: lib.nameValuePair ".omp/agent/rules/${n}" { source = "${rules}/${n}"; }) ruleNames))
  // lib.optionalAttrs (on "agent_instructions" && mode != "skip") {
    ".claude/CLAUDE.md".text = block (text + rtk);
    ".codex/AGENTS.md".text = block text;
    ".omp/agent/AGENTS.md".text = block "@~/.claude/CLAUDE.md\n";
  };
}
