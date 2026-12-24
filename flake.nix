{
  description = "atowm · NixOS boot, login, desktop and shell";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";
  inputs.nixpkgs-unstable.url = "github:NixOS/nixpkgs/nixpkgs-unstable";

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

  inputs.determinate.url = "https://flakehub.com/f/DeterminateSystems/determinate/3";
  inputs.agents.url = "github:ToxicPine/agents.nix/main";
  inputs.direnv-instant = {
    url = "github:Mic92/direnv-instant";
    inputs.nixpkgs.follows = "nixpkgs";
  };

  inputs.agent-browser-skills = {
    url = "github:vercel-labs/agent-browser/main";
    flake = false;
  };
  inputs.agent-desktop-skills = {
    url = "github:vercel-labs/agent-desktop/main";
    flake = false;
  };
  inputs.google-skills = {
    url = "github:googleworkspace/cli/a03c82b813732736e64d62910fd98f48b01a40c7";
    flake = false;
  };
  inputs.miscellaneous-skills = {
    url = "github:ToxicPine/skills/main";
    flake = false;
  };

  outputs = inputs@{ self, nixpkgs, uv2nix, pyproject-nix, pyproject-build-systems, ... }:
    let
      inherit (nixpkgs) lib;
      linux = [ "aarch64-linux" "x86_64-linux" ];
      each = lib.genAttrs (linux ++ [ "aarch64-darwin" "x86_64-darwin" ]);
      workspaceFor = pkgs: pkgs.callPackage ./workspace.nix {
        inherit uv2nix pyproject-nix pyproject-build-systems;
      };
      build = path: pkgs: pkgs.callPackage path { pythonSet = workspaceFor pkgs; };
      packageFor = build ./atowm/package.nix;
      actionFor = pkgs: pkgs.callPackage ./action/package.nix {
        pythonSet = workspaceFor pkgs;
        codex = cliFor pkgs "codex";
      };
      remoteFor = pkgs: pkgs.callPackage ./remote/package.nix {
        pythonSet = workspaceFor pkgs;
        # The pinned 26.05 package set doesn't include zmx yet.
        zmx = pkgs.zmx or inputs.nixpkgs-unstable.legacyPackages.${pkgs.stdenv.hostPlatform.system}.zmx;
      };
      agentNames = [ "codex" "opencode" "claude-code" "antigravity" ];
      cliFor = pkgs: name: let
        unstable = import inputs.nixpkgs-unstable {
          inherit (pkgs.stdenv.hostPlatform) system;
          config.allowUnfreePackages = [ "antigravity-cli" "claude-code" ];
        };
      in unstable.${if name == "antigravity" then "antigravity-cli" else name};
      agentFor = pkgs: name: cli:
        if name == "codex" then pkgs.callPackage ./coding-harness/codex/package.nix {
          codex = cli;
          pythonSet = workspaceFor pkgs;
        } else pkgs.callPackage ./coding-harness/common/package.nix {
          inherit cli;
          plugin = import (./coding-harness + "/${name}/package.nix");
          pythonSet = workspaceFor pkgs;
        };
      # Every Python package and its type stubs.
      devEnvFor = pkgs: (workspaceFor pkgs).mkVirtualEnv "atowm-dev" {
        atowm-action = [ ];
        atowm-codex = [ ];
        atowm-harness = [ "opencode" ];
        pygobject-stubs = [ ];
      };
      viewerFor = build ./viewer/package.nix;
      toolsFor = build ./tools/package.nix;
      kittyThemeFor = build ./kitty-theme/package.nix;
      nushellThemeFor = build ./nushell-theme/package.nix;
      prophecyThemeFor = pkgs: pkgs.callPackage ./prophecy-theme/package.nix { };
    in {
      lib = { mkPackage = packageFor; mkTools = toolsFor; };
      overlays.default = final: _: {
        atowm = packageFor final;
        atowm-tools = toolsFor final;
        atowm-remote = remoteFor final;
        atowm-viewer = viewerFor final;
        atowm-prophecy-theme = prophecyThemeFor final;
      };
      nixosModules = {
        wm.imports = [
          (import ./atowm/module.nix { inherit packageFor actionFor; })
          (import ./prophecy-theme/module.nix { themeFor = prophecyThemeFor; })
          self.nixosModules.kitty
          (import ./coding-harness/module.nix { inherit agentNames cliFor agentFor; })
          ./skydive/module.nix
        ];
        kitty = import ./kitty-theme/module.nix { themeFor = kittyThemeFor; };
        nushell = import ./nushell-theme/module.nix { themeFor = nushellThemeFor; };
        plymouth = ./plymouth-theme;
        hyprland-rewind = ./hyprland-rewind/module.nix;
        login = ./greeter;
        workstation = import ./nixos/workstation.nix { inherit inputs; };
        default.imports = with self.nixosModules; [ wm nushell plymouth login ];
      };

      nixosConfigurations = lib.genAttrs linux (system: lib.nixosSystem {
        modules = [
          { nixpkgs.hostPlatform = system; }
          self.nixosModules.workstation
          ./nixos/reference.nix
        ];
      });

      packages = each (system: let pkgs = nixpkgs.legacyPackages.${system}; in {
        tools = toolsFor pkgs;
        palette = pkgs.callPackage ./common/palette.nix { };
        gtk4-theme = pkgs.callPackage ./gtk4-theme/package.nix { };
        kitty-theme = kittyThemeFor pkgs;
        nushell-theme = nushellThemeFor pkgs;
        prophecy-theme = prophecyThemeFor pkgs;
        theme = pkgs.symlinkJoin {
          name = "atowm-theme";
          paths = with self.packages.${system}; [ gtk4-theme kitty-theme nushell-theme prophecy-theme ];
        };
      } // lib.optionalAttrs (pkgs.stdenv.isLinux || system == "aarch64-darwin")
        ((lib.genAttrs agentNames (name: agentFor pkgs name (cliFor pkgs name))) // {
          codex-requests = pkgs.runCommand "atowm-codex-requests.py" {
            nativeBuildInputs = [ (cliFor pkgs "codex") ];
          } ''
            export HOME="$TMPDIR"
            ${pkgs.python3.interpreter} -I ${./action/generate_requests.py} > "$out"
          '';
        })
      // lib.optionalAttrs pkgs.stdenv.isLinux {
        default = packageFor pkgs;
        action-host = actionFor pkgs;
        remote = remoteFor pkgs;
        viewer = viewerFor pkgs;
        plugin = pkgs.callPackage ./atowm/plugin/package.nix { };
        nested = pkgs.callPackage ./nested/package.nix {
          inherit (self.packages.${system}) palette;
          atowm = self.packages.${system}.default;
          themePackages = [ self.packages.${system}.prophecy-theme ];
        };
        plymouth = pkgs.callPackage ./plymouth-theme/theme.nix { };
        greeter = pkgs.callPackage ./greeter/package.nix {
          sessions = [{ name = "atowm"; command = [ "/run/current-system/sw/bin/atowm-session" ]; }];
        };
        waterfall = pkgs.callPackage ./skydive/package.nix { };
        hyprland-rewind = pkgs.callPackage ./hyprland-rewind/package.nix { };
      });

      checks = each (system: let
        pkgs = nixpkgs.legacyPackages.${system};
        packages = self.packages.${system};
        moduleArgs = {
          inherit pkgs;
          inherit (lib) nixosSystem;
          modules = self.nixosModules;
        };
      in {
        kitty = import ./kitty-theme/check.nix { inherit pkgs; theme = packages.kitty-theme; };
        nushell = import ./nushell-theme/check.nix { inherit pkgs; theme = packages.nushell-theme; };
        tools = pkgs.runCommand "atowm-tools-check" {
          nativeBuildInputs = [ packages.tools packages.tools.env ];
        } ''
          python -I -m unittest discover -s ${./tools/tests} -v
          atowmctl --help >/dev/null
          touch "$out"
        '';
        common = pkgs.runCommand "atowm-common-check" {
          nativeBuildInputs = [
            ((workspaceFor pkgs).mkVirtualEnv "atowm-common-env" { atowm-common = [ ]; })
          ];
        } ''
          cmp ${packages.palette} "$(python -I -c 'from atowm_common.colors import PALETTE_PATH; print(PALETTE_PATH)')"
          python -I -m unittest discover -s ${self}/common/tests -v
          touch "$out"
        '';
      } // lib.optionalAttrs (packages ? opencode) {
        plugins = pkgs.callPackage ./coding-harness/check.nix {
          inherit (packages) opencode claude-code antigravity;
        };
      } // lib.optionalAttrs pkgs.stdenv.isLinux {
        inherit (packages) default action-host remote viewer;
        # The Codex daemon reads managed preferences outside the Darwin build sandbox.
        codex = pkgs.callPackage ./coding-harness/codex/check.nix { client = packages.codex; };
        types = pkgs.callPackage ./check-python.nix {
          devEnv = devEnvFor pkgs;
          inherit (packages) codex-requests;
        };
        login = import ./greeter/check.nix moduleArgs;
        session = import ./atowm/checks/session.nix (moduleArgs // { inherit packages; });
        prophecy = import ./prophecy-theme/check.nix { atowm = packages.default; theme = packages.prophecy-theme; };
        services = pkgs.callPackage ./atowm/checks/services.nix { atowm = packages.default; };
        hyprland-rewind = import ./hyprland-rewind/check.nix (moduleArgs // { inherit packages; });
        modules = import ./check-modules.nix (moduleArgs // { inherit packages; });
      });

      devShells = each (system: let
        pkgs = nixpkgs.legacyPackages.${system};
        app = self.packages.${system}.default;
        devEnv = devEnvFor pkgs;
        inherit (pkgs.stdenv) isLinux;
        python = [ pkgs.uv pkgs.ty pkgs.ruff pkgs.gitMinimal ];
        env = { UV_PYTHON = pkgs.python3.interpreter; UV_PYTHON_DOWNLOADS = "never"; };
      in {
        default = pkgs.mkShell {
          packages = python ++ [ pkgs.nushell ]
            ++ (if isLinux then [ devEnv pkgs.clippy pkgs.rustfmt pkgs.hyprland pkgs.shellcheck ] else [ pkgs.python3 ]);
          inputsFrom = lib.optionals isLinux [ app self.packages.${system}.viewer ];
          env = env // lib.optionalAttrs isLinux {
            UV_NO_SYNC = "1";
            UV_PROJECT_ENVIRONMENT = "${devEnv}";
            TY_PYTHON = "${devEnv}";
          };
        };
        tools = pkgs.mkShell { packages = python ++ [ pkgs.python3 ]; inherit env; };
      } // lib.optionalAttrs isLinux {
        waterfall = pkgs.mkShell {
          inputsFrom = [ self.packages.${system}.waterfall ];
          packages = [ pkgs.clippy pkgs.rustfmt ];
        };
      });
    };
}
