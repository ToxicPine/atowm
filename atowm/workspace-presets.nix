{ lib }:
let
  inherit (lib) mkOption types;
  optional = type: description: mkOption {
    type = types.nullOr type;
    default = null;
    inherit description;
  };
  command = types.addCheck (types.nonEmptyListOf types.str) (argv: builtins.head argv != "");
  window = types.submodule {
    options = {
      localApp = optional types.nonEmptyStr "Desktop entry ID to launch locally.";
      remoteApp = optional types.nonEmptyStr "Desktop entry ID to stream over VNC.";
      localCommand = optional command "Local executable and arguments.";
      remoteCommand = optional command "Executable and arguments to run in an SSH terminal.";
      rightOf = optional types.ints.positive "Split to the right of this earlier window number.";
      below = optional types.ints.positive "Split below this earlier window number.";
      tabWith = optional types.ints.positive "Open a tab with this earlier window number.";
      size = optional (types.ints.between 1 99) "New window's percentage of its split.";
    };
  };
  layout = remote: mkOption {
    type = types.listOf window;
    default = [];
    description = if remote
      then "Windows for SSH projects. Omit to start empty."
      else "Windows for Home and local projects. Omit to start empty.";
    apply = entries: lib.imap1 (i: entry:
      let
        targets = [ entry.localApp entry.localCommand entry.remoteApp entry.remoteCommand ];
        anchors = builtins.filter (x: x != null) [ entry.rightOf entry.below entry.tabWith ];
        error = message: throw "Invalid atowm workspace preset window ${toString i}: ${message}";
      in
      if lib.count (x: x != null) targets != 1 then error "choose exactly one app or command"
      else if !remote && (entry.remoteApp != null || entry.remoteCommand != null)
        then error "remote launches require an SSH workspace"
      else if (if i == 1 then anchors != [] else builtins.length anchors != 1 || builtins.head anchors >= i)
        then error "every window after the first needs exactly one earlier anchor, the first none"
      else if entry.size != null && (i == 1 || entry.tabWith != null)
        then error "size requires a split"
      else lib.filterAttrs (_: value: value != null) entry
    ) entries;
  };
in mkOption {
  type = types.attrsOf (types.submodule {
    options.local = layout false;
    options.remote = layout true;
  });
  default = {};
  description = "Named layouts for workspace creation. Select one with defaultWorkspacePreset or nop atowm-new NAME.";
}
