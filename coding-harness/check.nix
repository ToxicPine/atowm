{ runCommand, desktop-file-utils, nodejs, opencode, claude-code, antigravity }:
runCommand "atowm-plugin-check" {
  nativeBuildInputs = [ desktop-file-utils nodejs opencode opencode.cli opencode.env claude-code antigravity ];
} ''
  export HOME="$TMPDIR" ATOWM_SOCKET="$TMPDIR/broker" ATOWM_TOKEN=local ATOWM_TASK=test
  for pkg in ${opencode} ${claude-code} ${antigravity}; do
    desktop-file-validate "$pkg"/share/applications/*.desktop
    "$pkg"/bin/atowm-* --version
  done
  claude=${claude-code}/share/atowm-claude
  agy=${antigravity}/share/atowm-antigravity/.agents/plugins/atowm
  ${claude-code.cli}/bin/claude plugin validate "$claude" --strict --json > /dev/null
  ${antigravity.cli}/bin/agy plugin validate "$agy" --strict --json > /dev/null
  python -I ${./common/check-hooks.py} "$claude/hooks/hooks.json" "$agy/hooks.json"
  python ${./opencode}/check.py ${opencode}/share/atowm-opencode
  node ${./opencode/check.mjs} ${opencode}/share/atowm-opencode/server.js
  node ${./opencode/check-legacy.mjs} ${./opencode/atowm.js}
  unset ATOWM_SOCKET ATOWM_TOKEN ATOWM_TASK
  PYTHONPATH=${../tools/tests} python -m unittest discover -s ${./common/tests} -v
  touch "$out"
''
