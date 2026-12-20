{
  description = "atowm · workspace reporting tools";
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

  outputs = { nixpkgs, uv2nix, pyproject-nix, pyproject-build-systems, ... }:
    let
      each = nixpkgs.lib.genAttrs [ "aarch64-linux" "x86_64-linux" "aarch64-darwin" "x86_64-darwin" ];
      workspace = uv2nix.lib.workspace.loadWorkspace { workspaceRoot = ./.; };
      packageFor = pkgs:
        let
          pythonSet = (pkgs.callPackage pyproject-nix.build.packages {
            python = pkgs.python3;
          }).overrideScope (pkgs.lib.composeManyExtensions [
            pyproject-build-systems.overlays.wheel
            (workspace.mkPyprojectOverlay { sourcePreference = "wheel"; })
          ]);
          env = pythonSet.mkVirtualEnv "atowm-tools-env" workspace.deps.default;
        in pkgs.runCommand "atowm-tools" { meta.mainProgram = "atowmctl"; } ''
          mkdir -p "$out/bin"
          ln -s ${env}/bin/atowmctl "$out/bin/atowmctl"
        '';
    in {
      lib.mkPackage = packageFor;
      packages = each (system: { default = packageFor nixpkgs.legacyPackages.${system}; });
      checks = each (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          tools = packageFor pkgs;
        in {
          default = pkgs.runCommand "atowm-tools-check" {
            nativeBuildInputs = [ pkgs.python3 pkgs.ruff pkgs.ty tools ];
          } ''
            cd ${./.}
            ty check --error-on-warning src tests
            ruff check --no-cache src tests
            PYTHONPATH=src python -m unittest discover -s tests -v
            atowmctl --help >/dev/null
            touch "$out"
          '';
        });
      devShells = each (system:
        let pkgs = nixpkgs.legacyPackages.${system}; in {
          default = pkgs.mkShell {
            packages = [ pkgs.python3 pkgs.uv pkgs.ty pkgs.ruff ];
            UV_PYTHON = pkgs.python3.interpreter;
            UV_PYTHON_DOWNLOADS = "never";
          };
        });
    };
}
