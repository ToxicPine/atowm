# Injected at build time. Keep helpers local to this autoload script.
if $nu.is-interactive and ($env.NO_COLOR? | is-empty) and ($env.TERM? != 'dumb') {
    let p = @palette@
    let command = {fg: $p.bright_cyan, attr: b}
    let highlight = {fg: $p.bright_white, bg: $p.selection}

    $env.config.show_banner = false
    $env.config.table.mode = 'light'
    # Use the terminal's ANSI slots for file listings. Keep custom dircolors intact.
    if $env.LS_COLORS? == null {
        $env.LS_COLORS = 'di=1;36:ln=1;35:ex=1;32:or=1;31:fi=37:pi=33:so=35:bd=33:cd=33:*.nu=1;36'
    }
    $env.config.color_config = ($env.config.color_config | merge {
        separator: $p.separator
        header: $command
        row_index: $p.bright_red
        hints: $p.bright_black
        empty: $p.bright_black
        nothing: $p.bright_black
        string: $p.white
        int: $p.bright_yellow
        float: $p.bright_yellow
        bool: $p.bright_magenta
        filesize: $p.cyan
        duration: $p.bright_blue
        datetime: $p.bright_blue
        range: $p.yellow
        binary: $p.magenta
        cell-path: $p.bright_cyan
        search_result: $highlight
        shape_internalcall: $command
        shape_external: $p.cyan
        shape_external_resolved: $command
        shape_externalarg: $p.white
        shape_keyword: {fg: $p.red, attr: b}
        shape_operator: $p.red
        shape_pipe: {fg: $p.red, attr: b}
        shape_redirection: $p.red
        shape_flag: $p.bright_blue
        shape_variable: $p.bright_magenta
        shape_vardecl: $p.magenta
        shape_int: $p.bright_yellow
        shape_float: $p.bright_yellow
        shape_bool: $p.bright_magenta
        shape_string: $p.bright_green
        shape_raw_string: $p.green
        shape_string_interpolation: $p.bright_green
        shape_filepath: $p.bright_cyan
        shape_directory: $p.bright_cyan
        shape_globpattern: $p.yellow
        shape_matching_brackets: {fg: $p.bright_white, attr: u}
        shape_garbage: $highlight
    })

    let cyan = (ansi $command)
    let red = (ansi {fg: $p.red, attr: b})
    let reset = (ansi reset)
    $env.PROMPT_COMMAND = {||
        let dir = match (do -i { $env.PWD | path relative-to $env.HOME }) {
            null => $env.PWD
            '' => '~'
            $relative => (['~' $relative] | path join)
        }
        let safe_dir = ($dir | str replace --all --regex '[[:cntrl:]]' '�')
        let color = if (is-admin) { $red } else { $cyan }
        $"($color)($safe_dir)($reset)"
    }
    $env.PROMPT_INDICATOR = $" ($red)»($reset) "
    $env.PROMPT_INDICATOR_VI_INSERT = $env.PROMPT_INDICATOR
    $env.PROMPT_INDICATOR_VI_NORMAL = $" ($cyan)‹($reset) "
    $env.PROMPT_MULTILINE_INDICATOR = $" ($red)·($reset) "
    $env.PROMPT_COMMAND_RIGHT = {||
        let code = ($env.LAST_EXIT_CODE? | default 0)
        if $code != 0 { $"($red)exit ($code)($reset)" } else { "" }
    }
}
