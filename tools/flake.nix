{
  description = "atowmctl workspace reporting client";
  inputs.workspace.url = "path:..";

  outputs = { workspace, ... }: {
    lib.mkPackage = workspace.lib.mkTools;
    packages = builtins.mapAttrs (_: p: { default = p.tools; }) workspace.packages;
    checks = builtins.mapAttrs (_: c: { default = c.tools; }) workspace.checks;
    devShells = builtins.mapAttrs (_: s: { default = s.tools; }) workspace.devShells;
  };
}
