# Pinned api-anything CLI plus its skill merged with Crewship's addendum
# (scripts/api_anything.py, blueprint/config/api-anything-skill.md).
{ callPackage, node }:
let
  mkPinned = callPackage ./lib/mk-pinned.nix { };
  addendum = ../../blueprint/config/api-anything-skill.md;
in
mkPinned.mkPinnedNpmPackage {
  name = "api-anything";
  inherit node;
  extraWrapperArgs = ''--set-default API_ANYTHING_BROWSER_ROOTS "[]"'';
  postInstall = ''
    mkdir -p "$out/share/crewship/skills/api-anything"
    if [ -f "$out/lib/node_modules/api-anything/skills/api-anything/SKILL.md" ]; then
      cat "$out/lib/node_modules/api-anything/skills/api-anything/SKILL.md" ${addendum} \
        > "$out/share/crewship/skills/api-anything/SKILL.md"
    else
      cp ${addendum} "$out/share/crewship/skills/api-anything/SKILL.md"
    fi
  '';
}
