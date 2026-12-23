//! The parts of Hyprland's JSON replies that atowm uses.

use anyhow::{Context, Result};
use serde::{Deserialize, Deserializer, de::Error};

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct WorkspaceRef {
    pub id: i64,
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
    pub name: String,
    pub monitor: String,
}

fn address<'de, D: Deserializer<'de>>(source: D) -> Result<u64, D::Error> {
    let text = String::deserialize(source)?;
    u64::from_str_radix(text.trim_start_matches("0x"), 16).map_err(D::Error::custom)
}

fn addresses<'de, D: Deserializer<'de>>(source: D) -> Result<Vec<u64>, D::Error> {
    Vec::<String>::deserialize(source)?
        .iter()
        .map(|text| u64::from_str_radix(text.trim_start_matches("0x"), 16).map_err(D::Error::custom))
        .collect()
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Window {
    #[serde(deserialize_with = "address")]
    pub address: u64,
    /// Only the selected tab of a group is visible.
    pub hidden: bool,
    pub at: [i32; 2],
    pub size: [i32; 2],
    pub workspace: WorkspaceRef,
    pub monitor: i64,
    pub floating: bool,
    pub class: String,
    pub title: String,
    pub pid: i32,
    /// Every window in the same tab group, in order. Empty outside a group.
    #[serde(deserialize_with = "addresses")]
    pub grouped: Vec<u64>,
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
    pub(crate) fn parse(reply: &[u8]) -> Result<Self> {
        fn next<T: for<'a> Deserialize<'a>>(source: &mut &[u8]) -> Result<T> {
            let mut stream = serde_json::Deserializer::from_slice(source).into_iter::<T>();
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

    pub fn focused_monitor(&self) -> Option<&Monitor> {
        self.monitors.iter().find(|monitor| monitor.focused)
    }

    /// The most recently focused window in a workspace.
    pub fn active_window(&self, workspace: &str) -> Option<&Window> {
        self.windows
            .iter()
            .filter(|window| window.workspace.name == workspace)
            .min_by_key(|window| window.focus_order)
    }

    pub fn on<'a>(&'a self, workspace: &'a str) -> impl Iterator<Item = &'a Window> {
        self.windows.iter().filter(move |window| window.workspace.name == workspace)
    }

    pub fn window(&self, address: u64) -> Option<&Window> {
        self.windows.iter().find(|window| window.address == address)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_a_batched_reply() {
        let reply = br#"[{"id":0,"name":"eDP-1","x":0,"y":0,"width":1600,"height":1000,"focused":true,
            "activeWorkspace":{"id":-1337,"name":"atowm-0123456789ab"}}]


[{"id":-1337,"name":"atowm-0123456789ab","monitor":"eDP-1","monitorID":0,"windows":2}]


[{"address":"0xa1","hidden":false,"at":[0,0],"size":[10,10],"workspace":{"id":-1337,"name":"atowm-0123456789ab"},
  "floating":false,"monitor":0,"class":"kitty","title":"one","pid":7,"grouped":["0xa1","0xb2"],"focusHistoryID":1},
 {"address":"0xb2","hidden":true,"at":[0,0],"size":[10,10],"workspace":{"id":-1337,"name":"atowm-0123456789ab"},
  "floating":false,"monitor":0,"class":"kitty","title":"two","pid":8,"grouped":["0xa1","0xb2"],"focusHistoryID":0}]


{"mice":[],"keyboards":[{"name":"k","layout":"us,de","active_keymap":"German","active_layout_index":1,"main":true}]}"#;
        let state = Snapshot::parse(reply).unwrap();
        assert_eq!(state.focused_monitor().unwrap().name, "eDP-1");
        assert_eq!(state.active_window("atowm-0123456789ab").unwrap().address, 0xb2);
        assert_eq!(state.windows[0].grouped, [0xa1, 0xb2]);
        assert_eq!(state.keyboards[0].active_layout_index, 1);
        assert!(Snapshot::parse(b"[]").is_err());
    }
}
