# Reads the checked-in manifest of rendered top-level paths. Nix evaluation must not read the
# rendered derivation outputs: doing so is import-from-derivation (IFD), which fails under
# `nix flake check --no-build`. tests/test_nix_golden.py checks these guards and entries
# against fresh render.py output.
{ lib, doc }:
let
  manifest = builtins.fromJSON (builtins.readFile ../render-manifest.json);
  on = name: doc.profiles.${name} or false;
  usage = let u = doc.usage or { }; in if lib.isAttrs u then u else { };
  runnerUp = let r = doc.runner_up or { }; in if lib.isAttrs r then r else { };
  conditions = {
    agents = on "agents";
    firstmate = on "firstmate";
    chat = on "chat";
    project_databases = on "project_databases";
    token_suggestions = doc ? token_suggestions;
    board = doc ? board;
    github_board = doc ? github_board;
    usage = (usage.endpoint or "") != "" && (usage.enabled or true);
    blaze_xfs = (runnerUp.build_gate or false) && ((runnerUp.blaze_xfs_mount or "") != "");
  };
  entryEnabled = entry: lib.any (name: conditions.${name} or false) entry.when;
  infinitary = let i = doc.infinitary or { }; in if lib.isAttrs i then i else { };
  configuredAccount = infinitary.account or "";
  infinitaryAccount = if configuredAccount == "" then doc.user or "crew" else configuredAccount;
  expandName = entry: builtins.replaceStrings [ "{infinitary_account}" ] [ infinitaryAccount ] entry.name;
in
{
  systemEtc = map expandName (lib.filter entryEnabled manifest.system.etc);
  homeEntries = map expandName (lib.filter entryEnabled manifest.home.entries);
}
