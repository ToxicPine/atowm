{
  description = "atowm · Python desktop shell and command-line client";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  inputs.pyproject-nix = {
    url = "github:pyproject-nix/pyproject.nix";
    inputs.nixpkgs.follows = "nixpkgs";
  };
  inputs.uv2nix = {
    url = "github:pyproject-nix/uv2nix";
    inputs.nixpkgs.follows = "nixpkgs";
    inputs.pyproject-nix.follows = "pyproject-nix";
  };
  inputs.pyproject-build-systems = {
    url = "github:pyproject-nix/build-system-pkgs";
    inputs.nixpkgs.follows = "nixpkgs";
    inputs.pyproject-nix.follows = "pyproject-nix";
    inputs.uv2nix.follows = "uv2nix";
  };

  outputs = { self, nixpkgs, uv2nix, pyproject-nix, pyproject-build-systems }:
    let
      each = systems: f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
      packageFor = pkgs: pkgs.callPackage ./nix/package.nix {
        inherit uv2nix pyproject-nix pyproject-build-systems;
      };
      typeSource = nixpkgs.lib.fileset.toSource {
        root = ./.;
        fileset = nixpkgs.lib.fileset.unions [
          ./pyproject.toml ./typings ./tests
          (nixpkgs.lib.fileset.fileFilter (f: f.hasExt "py") ./src)
        ];
      };
      linux = [ "x86_64-linux" "aarch64-linux" ];
    in {
      lib.mkPackage = packageFor;
      overlays.default = final: _: { atowm = packageFor final; };
      packages = each linux (pkgs: {
        default = packageFor pkgs;
      });
      checks = nixpkgs.lib.mapAttrs (system: { default }:
        let pkgs = nixpkgs.legacyPackages.${system}; in {
          inherit default;
          types = pkgs.runCommand "atowm-types" {
            nativeBuildInputs = [ pkgs.ty pkgs.ruff pkgs.python3 ];
          } ''
            cd ${typeSource}
            ty check --python ${default.devEnv} --error-on-warning src tests
            ruff check --no-cache src tests
            touch "$out"
          '';
          session = pkgs.callPackage ./nix/test.nix { atowm = default; };
        }) self.packages;
      devShells = each (linux ++ [ "aarch64-darwin" "x86_64-darwin" ]) (pkgs:
        let
          app = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
          isLinux = pkgs.stdenv.isLinux;
        in {
          default = pkgs.mkShell {
            packages = [ pkgs.uv pkgs.ty pkgs.ruff pkgs.gitMinimal ]
              ++ (if isLinux then [ app.devEnv ] ++ app.runtimeTools else [ pkgs.python3 ]);
            inputsFrom = pkgs.lib.optional isLinux app;
            env = {
              UV_PYTHON = pkgs.python3.interpreter;
              UV_PYTHON_DOWNLOADS = "never";
            } // pkgs.lib.optionalAttrs isLinux {
              UV_NO_SYNC = "1";
              UV_PROJECT_ENVIRONMENT = "${app.devEnv}";
              TY_PYTHON = "${app.devEnv}";
            };
          };
        });
    };
}
