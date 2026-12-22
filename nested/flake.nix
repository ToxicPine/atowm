{
  description = "Run atowm in a resizable Wayland window";
  inputs.atowm.url = "path:..";
  inputs.nixpkgs.follows = "atowm/nixpkgs";

  outputs = { self, atowm, nixpkgs }:
    let
      linux = [ "aarch64-linux" "x86_64-linux" ];
      each = nixpkgs.lib.genAttrs linux;
    in {
      packages = nixpkgs.lib.genAttrs (linux ++ [ "aarch64-darwin" ]) (system: {
        default = atowm.packages.${system}.nested;
      });
      checks = each (system: nixpkgs.lib.genAttrs [ "gnome" "kde" "sway" ] (host:
        nixpkgs.legacyPackages.${system}.callPackage ./tests {
          inherit host;
          app = self.packages.${system}.default;
        }));
      devShells = each (system: {
        default = nixpkgs.legacyPackages.${system}.mkShell {
          inputsFrom = [ self.packages.${system}.default.compositor ];
        };
      });
    };
}
