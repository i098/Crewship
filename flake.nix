{
  description = "Crewship fleet tools, pinned";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    system-manager = {
      url = "github:numtide/system-manager/release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    home-manager = {
      url = "github:nix-community/home-manager/release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, system-manager, home-manager }:
    let
      systems = [ "x86_64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
      # One package per file in nix/pkgs; the file name is the package name.
      pkgsFor = pkgs: nixpkgs.lib.fix (self:
        nixpkgs.lib.mapAttrs' (f: _: {
          name = nixpkgs.lib.removeSuffix ".nix" f;
          value = nixpkgs.lib.callPackageWith (pkgs // self) (./nix/pkgs + "/${f}") { };
        }) (builtins.readDir ./nix/pkgs));
      golden = import ./nix/tests/golden.nix {
        pkgs = nixpkgs.legacyPackages.x86_64-linux;
        inherit system-manager home-manager;
      };
    in {
      packages = forAll (pkgs: pkgsFor pkgs // {
        # The bootstrap runs these two with `nix run`, so the cache must hold them.
        system-manager = system-manager.packages.${pkgs.stdenv.hostPlatform.system}.default;
        home-manager = home-manager.packages.${pkgs.stdenv.hostPlatform.system}.default;
      });
      checks = forAll (pkgs: pkgsFor pkgs // golden.checks);
      inherit (golden) homeConfigurations;
      systemConfigs = {
        test-v1 = import ./nix/tests/smoke.nix { pkgs = nixpkgs.legacyPackages.x86_64-linux; inherit system-manager; } "v1" "";
        test-v2 = import ./nix/tests/smoke.nix { pkgs = nixpkgs.legacyPackages.x86_64-linux; inherit system-manager; } "v2" "added=in-v2\n";
      } // golden.systemConfigs;
    };
}
