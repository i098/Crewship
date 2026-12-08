{
  description = "Crewship fleet tools, pinned";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
      # One package per file in nix/pkgs; the file name is the package name.
      pkgsFor = pkgs: nixpkgs.lib.fix (self:
        nixpkgs.lib.mapAttrs' (f: _: {
          name = nixpkgs.lib.removeSuffix ".nix" f;
          value = nixpkgs.lib.callPackageWith (pkgs // self) (./nix/pkgs + "/${f}") { };
        }) (builtins.readDir ./nix/pkgs));
    in {
      packages = forAll pkgsFor;
      checks = forAll pkgsFor;
    };
}
