use std/assert
let colors = $env.config.color_config
assert equal $env.config.table.mode 'light'
assert ($env.LS_COLORS | str contains 'di=1;36')
assert equal $colors.header.fg $colors.shape_internalcall.fg
assert ($colors.header.fg | str starts-with '#')
assert equal ($env.PROMPT_INDICATOR | ansi strip) ' » '
cd ~
assert equal (do $env.PROMPT_COMMAND | ansi strip) '~'
mkdir 'project one'
cd 'project one'
assert equal (do $env.PROMPT_COMMAND | ansi strip) '~/project one'
$env.LAST_EXIT_CODE = 42
assert equal (do $env.PROMPT_COMMAND_RIGHT | ansi strip) 'exit 42'
$env.LAST_EXIT_CODE = 0
assert equal (do $env.PROMPT_COMMAND_RIGHT) ''
touch ($nu.home-dir | path join 'theme-ok')
