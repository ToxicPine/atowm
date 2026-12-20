{ pkgs, config, user }:
let
  profile = config.system.path;
  skills = config.programs.skills.users.${user}.package;
  browser = config.xdg.mime.defaultApplications."x-scheme-handler/https";
in
assert config.users.users.${user}.hashedPassword == "" -> config.security.pam.services.greetd.allowNullPassword;
pkgs.runCommand "atowm-workstation-check" { } ''
  for tool in git gh jq jj agy claude codex opencode direnv-instant nmtui lp qutebrowser waterfall upower powerprofilesctl; do
    test -x "${profile}/bin/$tool"
  done
  test -f "${profile}/share/applications/${browser}"
  test ! -e "${profile}/share/applications/cups.desktop"

  for target in .agents .codex; do
    for skill in agent-browser dogfood agent-desktop agent-desktop-macos gws-shared xs; do
      test -f "${skills}/$target/skills/$skill/SKILL.md"
    done
  done

  export HOME=$TMPDIR/home TERM=xterm-256color XDG_DATA_DIRS=${profile}/share
  mkdir -p "$HOME/.config/nushell"
  touch "$HOME/.config/nushell/"{env,config}.nu
  unset NO_COLOR
  ${profile}/bin/nu --no-history --login -e '
    use std/assert
    assert equal $env.config.table.mode light
    assert ($env.config.hooks.pre_prompt | is-not-empty)
    assert ($env.config.hooks.pre_execution | is-not-empty)
    touch ($env.HOME | path join "hooks-ok")
    exit
  ' </dev/null
  test -f "$HOME/hooks-ok"
  touch "$out"
''
