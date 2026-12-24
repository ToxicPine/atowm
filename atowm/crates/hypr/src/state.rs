//! The parts of Hyprland's JSON replies that atowm uses.

use anyhow::{Context, Result};
use serde::{Deserialize, Deserializer, de::Error};

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
pub struct WorkspaceRef {
    pub id: i64,
    /// Without the monitor that this part of an extended workspace belongs to.
    #[serde(deserialize_with = "read_whole")]
    pub name: String,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Monitor {
    pub id: i64,
    pub name: String,
    pub x: i32,
    pub y: i32,
    pub focused: bool,
    pub active_workspace: WorkspaceRef,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Workspace {
    pub id: i64,
    #[serde(deserialize_with = "read_whole")]
    pub name: String,
    pub monitor: String,
    #[serde(rename = "hasfullscreen")]
    pub fullscreen: bool,
}

/// On all monitors but the first, a part of an extended workspace is called `WORKSPACE@MONITOR`.
/// `spread` in the layout plugin makes them. To everyone else, they are the same workspace.
fn read_whole<'de, D: Deserializer<'de>>(source: D) -> Result<String, D::Error> {
    let mut name = String::deserialize(source)?;
    name.truncate(name.find('@').unwrap_or(name.len()));
    Ok(name)
}

/// The address of a window, or its number.
pub(crate) fn hexadecimal(text: &str) -> Result<u64, std::num::ParseIntError> {
    u64::from_str_radix(text.trim_start_matches("0x"), 16)
}

fn read_hexadecimal<'de, D: Deserializer<'de>>(source: D) -> Result<u64, D::Error> {
    hexadecimal(&String::deserialize(source)?).map_err(D::Error::custom)
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Window {
    /// Never reused, and small enough for every client. The layout plugin uses it too.
    #[serde(rename = "stableId", deserialize_with = "read_hexadecimal")]
    pub id: u64,
    #[serde(deserialize_with = "read_hexadecimal")]
    pub address: u64,
    pub workspace: WorkspaceRef,
    pub monitor: i64,
    pub floating: bool,
    pub class: String,
    pub title: String,
    pub pid: i32,
    /// 0 is the most recently focused window.
    #[serde(rename = "focusHistoryID")]
    pub focus_order: i64,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Keyboard {
    pub name: String,
    /// Comma-separated XKB layouts.
    pub layout: String,
    pub active_keymap: String,
    #[serde(default)]
    pub active_layout_index: usize,
    pub main: bool,
}

#[derive(Deserialize)]
struct Devices {
    keyboards: Vec<Keyboard>,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Snapshot {
    pub monitors: Vec<Monitor>,
    pub workspaces: Vec<Workspace>,
    pub windows: Vec<Window>,
    pub keyboards: Vec<Keyboard>,
}

impl Snapshot {
    pub(crate) fn parse(reply: &str) -> Result<Self> {
        fn next<T: for<'a> Deserialize<'a>>(source: &mut &str) -> Result<T> {
            let mut stream = serde_json::Deserializer::from_str(source).into_iter::<T>();
            let value = stream.next().context("Hyprland sent an incomplete reply")??;
            let read = stream.byte_offset();
            *source = &source[read..];
            Ok(value)
        }
        let mut rest = reply;
        Ok(Self {
            monitors: next(&mut rest)?,
            workspaces: next(&mut rest)?,
            windows: next(&mut rest)?,
            keyboards: next::<Devices>(&mut rest)?.keyboards,
        })
    }

    pub fn has_workspace(&self, name: &str) -> bool {
        self.workspaces.iter().any(|workspace| workspace.name == name)
    }

    /// Give a workspace the name that it is about to have.
    pub fn rename(&mut self, id: i64, name: &str) {
        let shown = self.monitors.iter_mut().map(|monitor| &mut monitor.active_workspace);
        let used = self.windows.iter_mut().map(|window| &mut window.workspace);
        for place in shown.chain(used).filter(|place| place.id == id) {
            name.clone_into(&mut place.name);
        }
        for workspace in self.workspaces.iter_mut().filter(|workspace| workspace.id == id) {
            name.clone_into(&mut workspace.name);
        }
    }

    pub fn focused_monitor(&self) -> Option<&Monitor> {
        self.monitors.iter().find(|monitor| monitor.focused)
    }

    /// Whether a window fills the whole monitor.
    pub fn covered(&self, monitor: &Monitor) -> bool {
        let shown = monitor.active_workspace.id;
        self.workspaces.iter().any(|workspace| workspace.id == shown && workspace.fullscreen)
    }

    pub fn on<'a>(&'a self, workspace: &'a str) -> impl Iterator<Item = &'a Window> {
        self.windows.iter().filter(move |window| window.workspace.name == workspace)
    }

    pub fn window(&self, id: u64) -> Option<&Window> {
        self.windows.iter().find(|window| window.id == id)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_a_batched_reply() {
        let reply = r#"[{"id":0,"name":"eDP-1","x":0,"y":0,"width":1600,"height":1000,"focused":true,
            "activeWorkspace":{"id":-1337,"name":"atowm-0123456789ab"}}]


[{"id":-1337,"name":"atowm-0123456789ab","monitor":"eDP-1","monitorID":0,"windows":2,
  "hasfullscreen":true}]


[{"address":"0xa1","stableId":"1a","workspace":{"id":-1337,"name":"atowm-0123456789ab"},
  "floating":false,"monitor":0,"class":"kitty","title":"one","pid":7,"focusHistoryID":1},
 {"address":"0xb2","stableId":"1b","workspace":{"id":-1338,"name":"atowm-0123456789ab@DP-1"},
  "floating":false,"monitor":1,"class":"kitty","title":"two","pid":8,"focusHistoryID":0}]


{"mice":[],"keyboards":[{"name":"k","layout":"us,de","active_keymap":"German","active_layout_index":1,"main":true}]}"#;
        let state = Snapshot::parse(reply).unwrap();
        assert_eq!(state.focused_monitor().unwrap().name, "eDP-1");
        assert!(state.covered(state.focused_monitor().unwrap()));
        assert_eq!(state.on("atowm-0123456789ab").map(|window| window.id).collect::<Vec<_>>(), [0x1a, 0x1b]);
        assert_eq!(state.keyboards[0].active_layout_index, 1);
        assert!(Snapshot::parse("[]").is_err());
    }
}
