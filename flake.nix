{
  description = "atowm · NixOS desktop session and Nushell theme";

  inputs.atowm.url = "path:./python";
  inputs.nixpkgs.follows = "atowm/nixpkgs";

  outputs = { self, atowm, nixpkgs }:
    let
      inherit (nixpkgs.lib) mapAttrs;
      pkgsFor = system: nixpkgs.legacyPackages.${system};
    in {
      nixosModules = {
        wm = import ./nix/module.nix { packageFor = atowm.lib.mkPackage; };
        nushell = ./nix/nushell.nix;
        default.imports = [ self.nixosModules.wm self.nixosModules.nushell ];
      };

      inherit (atowm) overlays;
      packages = mapAttrs (system: packages: packages // {
        theme = (pkgsFor system).callPackage ./nix/theme.nix { };
      }) atowm.packages;

      checks = mapAttrs (system: checks: checks // {
        nushell = import ./nix/check-nushell.nix {
          pkgs = pkgsFor system;
          inherit (nixpkgs.lib) nixosSystem;
          modules = self.nixosModules;
        };
      }) atowm.checks;

      devShells = mapAttrs (system: shells: {
        default = shells.default.overrideAttrs (old: {
          nativeBuildInputs = old.nativeBuildInputs ++ [ (pkgsFor system).nushell ];
        });
      }) atowm.devShells;
    };
}
