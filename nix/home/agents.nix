# The agent files that Ansible writes at run time (scripts/skills.py rules, scripts/instructions.py), as
# home.file entries: a fresh agent session reads its rules and global instructions from the Nix home.
# Same conditions and text as agents.yml: public_skills gives the public omp rules (without the two browser
# rules when fleet_browsers is off); agent_instructions gives the instructions in the instructions_mode form
# that an account without its own text gets. takeover.sh moves the Ansible copies aside first.
{ lib, cs, pkgs, ... }:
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
in
{
  # The renderer cannot inspect a live home. Seed writable files before timers start.
  home.activation.seedOmpProfile = lib.mkIf (on "agents") (lib.hm.dag.entryBetween
    [ "startUserTimers" ] [ "linkGeneration" ] ''
      if [[ -L "$HOME/.omp" || -L "$HOME/.omp/agent" ]]; then
        echo "Crewship: keeping externally managed OMP directory; skipping seeds" >&2
      else
        run ${pkgs.python3}/bin/python3 ${../../blueprint/maintenance/crewship-omp-profile} \
          "$HOME/.omp" agent \
          --config ${../../blueprint/config/omp.yml} \
          --models ${../../blueprint/config/omp-models.yml} \
          --lsp ${../../blueprint/config/omp-lsp.json}
      fi
    '');
  home.file = lib.optionalAttrs (on "public_skills")
    (lib.listToAttrs (map (n: lib.nameValuePair ".omp/agent/rules/${n}" { source = "${rules}/${n}"; }) ruleNames))
  // lib.optionalAttrs (on "agent_instructions" && mode != "skip") {
    ".claude/CLAUDE.md".text = block text;
    ".codex/AGENTS.md".text = block text;
    ".omp/agent/AGENTS.md".text = block "@~/.claude/CLAUDE.md\n";
  };
}
