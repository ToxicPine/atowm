//! Commands as Lua, the language Hyprland's own configuration uses.

use crate::WorkspaceRef;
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

/// Workspaces are names, which atowm derives from the task ID.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Dispatch {
    Workspace(String),
    /// Show a workspace on the focused monitor, wherever it was before.
    BringWorkspace(String),
    RenameWorkspace {
        workspace: WorkspaceRef,
        name: String,
    },
    /// Move a window, by its address, without following it.
    MoveToWorkspace {
        window: u64,
        workspace: String,
    },
    /// Focus a window, by its address, wherever it is.
    FocusWindow(u64),
    Exit,
}

impl Dispatch {
    fn lua(&self) -> String {
        match self {
            Self::Workspace(name) => {
                format!("hl.dsp.focus({{ workspace = {} }})", quote(&format!("name:{name}")))
            }
            Self::BringWorkspace(name) => format!(
                "hl.dsp.focus({{ workspace = {}, on_current_monitor = true }})",
                quote(&format!("name:{name}"))
            ),
            Self::RenameWorkspace { workspace, name } => {
                // One that was made by name has a negative number, which would mean a step back.
                let selector = match workspace.id {
                    1.. => workspace.id.to_string(),
                    _ => format!("name:{}", workspace.name),
                };
                let (selector, name) = (quote(&selector), quote(name));
                format!("hl.dsp.workspace.rename({{ workspace = {selector}, name = {name} }})")
            }
            Self::MoveToWorkspace { window, workspace } => format!(
                "hl.dsp.window.move({{ workspace = {}, follow = false, window = \"address:0x{window:x}\" }})",
                quote(&format!("name:{workspace}"))
            ),
            Self::FocusWindow(window) => format!("hl.dsp.focus({{ window = \"address:0x{window:x}\" }})"),
            Self::Exit => "hl.dsp.exit()".into(),
        }
    }
}

/// Run every command in order. The first failure ends it.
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
