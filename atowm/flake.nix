{
  description = "atowm desktop shell and compositor";
  inputs.workspace.url = "path:..";

  outputs = { workspace, ... }:
    let linux = f: builtins.mapAttrs f (builtins.removeAttrs workspace.packages [
      "aarch64-darwin" "x86_64-darwin"
    ]); in {
      inherit (workspace) lib overlays;
      packages = linux (_: packages: { inherit (packages) default sway tools remote viewer; });
      checks = linux (system: _: { inherit (workspace.checks.${system}) default types session sway-focus tools remote viewer; });
      devShells = builtins.mapAttrs (_: shells: { inherit (shells) default; }) workspace.devShells;
    };
}
