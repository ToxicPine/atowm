//! Commands as Lua, the language Hyprland's own configuration uses.

use std::fmt::Write;

/// Quote any text as a Lua string. Every byte outside printable ASCII becomes a decimal escape.
pub fn quote(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for byte in text.bytes() {
        match byte {
            b'"' | b'\\' => {
                out.push('\\');
                out.push(byte as char);
            }
            b' '..=b'~' => out.push(byte as char),
            _ => write!(out, "\\{byte:03}").expect("writing to a string cannot fail"),
        }
    }
    out.push('"');
    out
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Direction {
    Left,
    Right,
    Up,
    Down,
}

impl Direction {
    fn name(self) -> &'static str {
        match self {
            Self::Left => "left",
            Self::Right => "right",
            Self::Up => "up",
            Self::Down => "down",
        }
    }
}

/// Windows are addresses. Workspaces are names, which atowm derives from the task ID.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Dispatch {
    Workspace(String),
    RenameWorkspace {
        id: i64,
        name: String,
    },
    FocusWindow(u64),
    CloseWindow(u64),
    ToggleFullscreen(u64),
    ToggleFloating(u64),
    /// Move without following it.
    MoveToWorkspace {
        window: u64,
        workspace: String,
    },
    /// Turn a window into a tab group that later windows join.
    Group(u64),
    /// Join the tab group in this direction, if there is one.
    IntoGroup {
        window: u64,
        direction: Direction,
    },
    /// Leave the tab group and tile beside it.
    OutOfGroup {
        window: u64,
        direction: Direction,
    },
    /// Select a tab by its position, starting at 1.
    SelectTab {
        window: u64,
        index: usize,
    },
    /// Where the next tiled window opens.
    Preselect(Direction),
    Exit,
}

fn window(address: u64) -> String {
    format!("window = \"address:0x{address:x}\"")
}

impl Dispatch {
    fn lua(&self) -> String {
        match self {
            Self::Workspace(name) => {
                format!("hl.dsp.focus({{ workspace = {} }})", quote(&format!("name:{name}")))
            }
            Self::RenameWorkspace { id, name } => {
                format!("hl.dsp.workspace.rename({{ workspace = \"{id}\", name = {} }})", quote(name))
            }
            Self::FocusWindow(id) => format!("hl.dsp.focus({{ {} }})", window(*id)),
            Self::CloseWindow(id) => format!("hl.dsp.window.close({{ {} }})", window(*id)),
            Self::ToggleFullscreen(id) => {
                format!("hl.dsp.window.fullscreen({{ {} }})", window(*id))
            }
            Self::ToggleFloating(id) => {
                format!("hl.dsp.window.float({{ action = \"toggle\", {} }})", window(*id))
            }
            Self::MoveToWorkspace { window: id, workspace } => format!(
                "hl.dsp.window.move({{ workspace = {}, follow = false, {} }})",
                quote(&format!("name:{workspace}")),
                window(*id)
            ),
            Self::Group(id) => format!("hl.dsp.group.toggle({{ {} }})", window(*id)),
            Self::IntoGroup { window: id, direction } => {
                format!("hl.dsp.window.move({{ into_group = \"{}\", {} }})", direction.name(), window(*id))
            }
            Self::OutOfGroup { window: id, direction } => {
                format!("hl.dsp.window.move({{ out_of_group = \"{}\", {} }})", direction.name(), window(*id))
            }
            Self::SelectTab { window: id, index } => {
                format!("hl.dsp.group.active({{ index = {index}, {} }})", window(*id))
            }
            Self::Preselect(direction) => {
                format!("hl.dsp.layout(\"preselect {}\")", &direction.name()[..1])
            }
            Self::Exit => "hl.dsp.exit()".into(),
        }
    }
}

pub struct Lua;

impl Lua {
    pub(crate) fn sequence(commands: &[Dispatch]) -> String {
        let mut code = String::from(
            "local function run(d) local r = hl.dispatch(d) \
             if r and r.ok == false then error(r.error, 0) end end",
        );
        for command in commands {
            write!(code, " run({})", command.lua()).expect("writing to a string cannot fail");
        }
        code
    }
}

/// Drop Hyprland's prefixes and stack traces from an error reply.
pub(crate) fn explain(reply: &str) -> String {
    let line = reply.lines().next().unwrap_or_default();
    let text = line.trim_start_matches("error: ").trim();
    if text.is_empty() { "Hyprland rejected the command".into() } else { text.into() }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_cannot_escape_its_lua_string() {
        assert_eq!(quote(r#"a" .. os.exit() .. "\"#), r#""a\" .. os.exit() .. \"\\""#);
        assert_eq!(quote("é\n"), r#""\195\169\010""#);
    }
}
