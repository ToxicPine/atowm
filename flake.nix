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

  # The Wayland core, native window and app bridge for macOS.
  inputs.wawona = {
    url = "github:ToxicPine/Wawona/atowm";
    flake = false;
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
      packageFor = pkgs: pkgs.callPackage ./atowm/package.nix {
        pythonSet = workspaceFor pkgs;
        codex = cliFor pkgs "codex";
      };
      remoteFor = pkgs: pkgs.callPackage ./remote/package.nix {
        pythonSet = workspaceFor pkgs;
        # The pinned 26.05 package set doesn't include zmx yet.
        zmx = pkgs.zmx or (pkgs.callPackage ({ stdenv }: inputs.nixpkgs-unstable.legacyPackages.${stdenv.hostPlatform.system}.zmx) { });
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
      viewerFor = build ./viewer/package.nix;
      toolsFor = build ./tools/package.nix;
      kittyThemeFor = build ./kitty-theme/package.nix;
      nushellThemeFor = build ./nushell-theme/package.nix;
      # The desktop's own dependencies, ported where nixpkgs stops at Linux.
      desktopFor = pkgs: if pkgs.stdenv.isDarwin
        then import ./darwin { inherit lib pkgs; inherit (inputs) wawona; } else pkgs;
    in {
      lib = { mkPackage = packageFor; mkTools = toolsFor; };
      overlays.default = final: _: {
        atowm = packageFor final;
        atowm-tools = toolsFor final;
        atowm-remote = remoteFor final;
        atowm-viewer = viewerFor final;
      };
      nixosModules = {
        wm.imports = [
          (import ./atowm/module.nix { inherit packageFor; })
          self.nixosModules.kitty
          (import ./coding-harness/module.nix { inherit agentNames cliFor agentFor; })
          ./skydive/module.nix
        ];
        kitty = import ./kitty-theme/module.nix { themeFor = kittyThemeFor; };
        nushell = import ./nushell-theme/module.nix { themeFor = nushellThemeFor; };
        plymouth = ./plymouth-theme;
        sway-rewind = ./sway-rewind/module.nix;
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
        theme = pkgs.symlinkJoin {
          name = "atowm-theme";
          paths = with self.packages.${system}; [ gtk4-theme kitty-theme nushell-theme ];
        };
      } // lib.optionalAttrs (pkgs.stdenv.isLinux || system == "aarch64-darwin") (let
        desktop = desktopFor pkgs;
      in lib.genAttrs agentNames (name: agentFor pkgs name (cliFor pkgs name)) // {
        codex-requests = pkgs.runCommand "atowm-codex-requests.py" {
          nativeBuildInputs = [ (cliFor pkgs "codex") ];
        } ''
          export HOME="$TMPDIR"
          ${pkgs.python3.interpreter} -I ${./atowm/generate_codex.py} > "$out"
        '';
        default = packageFor desktop;
        viewer = viewerFor desktop;
        remote = remoteFor desktop;
        sway = desktop.callPackage ./atowm/sway { };
        nested = desktop.callPackage ./nested/package.nix {
          inherit (self.packages.${system}) sway palette;
          atowm = self.packages.${system}.default;
        };
      }) // lib.optionalAttrs (system == "aarch64-darwin") {
        inherit (desktopFor pkgs) wawona-desktop wawona-app;
        desktop = self.packages.${system}.nested.fullscreen;
        macos-vm = (import nixpkgs {
          inherit system;
          config.allowUnfreePredicate = package: lib.getName package == "tart";
        }).callPackage ./darwin/vm { };
      } // lib.optionalAttrs pkgs.stdenv.isLinux {
        plymouth = pkgs.callPackage ./plymouth-theme/theme.nix { };
        greeter = pkgs.callPackage ./greeter/package.nix {
          sessions = [{ name = "atowm"; command = [ "/run/current-system/sw/bin/atowm-session" ]; }];
        };
        waterfall = pkgs.callPackage ./skydive/package.nix { };
        sway-rewind = pkgs.callPackage ./sway-rewind/package.nix { };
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
        inherit (packages) default remote viewer;
        # The Codex daemon reads managed preferences outside the Darwin build sandbox.
        codex = pkgs.callPackage ./coding-harness/codex/check.nix { client = packages.codex; };
        types = pkgs.callPackage ./check-python.nix {
          inherit (packages.default) devEnv;
          inherit (packages) codex-requests;
        };
        sway-focus = pkgs.callPackage ./atowm/sway/upstream/check.nix {
          sway = pkgs.callPackage ./atowm/sway/upstream { };
        };
        session = pkgs.callPackage ./atowm/tests/session.nix {
          atowm = packages.default;
          inherit (packages) sway remote viewer;
        };
        login = import ./greeter/check.nix moduleArgs;
        sway-rewind = import ./sway-rewind/check.nix (moduleArgs // { inherit packages; });
        modules = import ./check-modules.nix (moduleArgs // { inherit packages; });
      });

      devShells = each (system: let
        pkgs = nixpkgs.legacyPackages.${system};
        inherit (self.packages.${system}) remote viewer;
        app = self.packages.${system}.default;
        inherit (pkgs.stdenv) isLinux;
        desktop = isLinux || system == "aarch64-darwin";
        python = [ pkgs.uv pkgs.ty pkgs.ruff pkgs.gitMinimal ];
        env = { UV_PYTHON = pkgs.python3.interpreter; UV_PYTHON_DOWNLOADS = "never"; };
      in {
        default = pkgs.mkShell {
          packages = python ++ [ pkgs.nushell ]
            ++ (if desktop then lib.optional isLinux remote ++ app.runtimeTools ++ [ app.devEnv ] else [ pkgs.python3 ]);
          inputsFrom = lib.optionals desktop [ app viewer ];
          env = env // lib.optionalAttrs desktop {
            UV_NO_SYNC = "1";
            UV_PROJECT_ENVIRONMENT = "${app.devEnv}";
            TY_PYTHON = "${app.devEnv}";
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
