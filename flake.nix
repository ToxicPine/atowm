{
  description = "atowm · NixOS boot, login, desktop and shell";

  inputs.atowm.url = "path:./python";
  inputs.nixpkgs.follows = "atowm/nixpkgs";

  outputs = { self, atowm, nixpkgs }:
    let
      inherit (nixpkgs.lib) mapAttrs;
      pkgsFor = system: nixpkgs.legacyPackages.${system};
    in {
      nixosModules = {
        wm.imports = [
          (import ./nix/module.nix { packageFor = atowm.lib.mkPackage; })
          ./nix/integrations/waterfall.nix
        ];
        nushell = ./nix/nushell.nix;
        plymouth = ./nix/plymouth;
        login = ./nix/login;
        default.imports = with self.nixosModules; [ wm nushell plymouth login ];
      };

      inherit (atowm) overlays;
      packages = mapAttrs (system: packages: packages // {
        theme = (pkgsFor system).callPackage ./nix/theme.nix { };
        plymouth = (pkgsFor system).callPackage ./nix/plymouth/theme.nix { };
        greeter = (pkgsFor system).callPackage ./nix/login/package.nix {
          sessions = [{ name = "atowm"; command = [ "/run/current-system/sw/bin/atowm-session" ]; }];
        };
        waterfall = (pkgsFor system).callPackage ./nix/waterfall.nix { };
      }) atowm.packages;

      checks = mapAttrs (system: checks: checks // {
        login = import ./nix/login/check.nix {
          pkgs = pkgsFor system;
          inherit (nixpkgs.lib) nixosSystem;
          modules = self.nixosModules;
        };
        nushell = import ./nix/check-nushell.nix {
          pkgs = pkgsFor system;
          inherit (nixpkgs.lib) nixosSystem;
          modules = self.nixosModules;
        };
      }) atowm.checks;

      devShells = mapAttrs (system: shells: let pkgs = pkgsFor system; in {
        default = shells.default.overrideAttrs (old: {
          nativeBuildInputs = old.nativeBuildInputs ++ [ pkgs.nushell ];
        });
      } // nixpkgs.lib.optionalAttrs pkgs.stdenv.isLinux {
        waterfall = pkgs.mkShell {
          inputsFrom = [ self.packages.${system}.waterfall ];
          packages = [ pkgs.clippy pkgs.rustfmt ];
        };
      }) atowm.devShells;
    };
}
