# Reads the checked-in manifest of rendered top-level paths. Nix evaluation must not read the
# rendered derivation outputs: doing so is import-from-derivation (IFD), which fails under
# `nix flake check --no-build`. tests/test_nix_golden.py checks these guards and entries
# against fresh render.py output.
{ lib, doc }:
let
  manifest = builtins.fromJSON (builtins.readFile ../render-manifest.json);
  on = name: doc.profiles.${name} or false;
  # Every home file the renderer made is native Nix now (nix/home/agents.nix), so only the agents /etc entry is left.
  conditions = {
    agents = on "agents";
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
