//! A workspace's splits, tabs and stacks, as the layout plugin describes them.

use serde::Deserialize;

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
}

/// The names that Sway uses, which `atowm list` prints too.
#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Arrangement {
    SplitH,
    SplitV,
    Tabbed,
    Stacked,
    #[default]
    None,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Node {
    pub id: u64,
    pub name: Option<String>,
    pub app_id: String,
    pub pid: Option<i32>,
    pub layout: Arrangement,
    /// In the coordinates of the whole desktop.
    pub rect: Rect,
    /// The title, from the corner of the container around it.
    pub deco_rect: Rect,
    pub focused: bool,
    pub visible: bool,
    pub nodes: Vec<Node>,
    pub floating_nodes: Vec<Node>,
    /// The children, most recently focused first.
    pub focus: Vec<u64>,
}

impl Node {
    pub fn parse(reply: &str) -> anyhow::Result<Self> {
        Ok(serde_json::from_str(reply)?)
    }

    pub fn is_window(&self) -> bool {
        self.pid.is_some()
    }

    /// Whether its children share one place, behind their titles.
    pub fn is_group(&self) -> bool {
        matches!(self.layout, Arrangement::Tabbed | Arrangement::Stacked)
    }

    fn children(&self) -> impl Iterator<Item = &Self> {
        self.nodes.iter().chain(&self.floating_nodes)
    }

    /// Every window, tiled ones first.
    pub fn windows(&self) -> Vec<&Self> {
        if self.is_window() {
            return vec![self];
        }
        self.children().flat_map(Self::windows).collect()
    }

    /// The window that gets focus when this one does.
    pub fn front(&self) -> Option<&Self> {
        if self.is_window() {
            return Some(self);
        }
        let recent = self.focus.iter().find_map(|id| self.nodes.iter().find(|node| node.id == *id));
        recent.or(self.nodes.first())?.front()
    }

    /// From the workspace down to the focused window.
    fn focus_path(&self) -> Vec<&Self> {
        if self.focused {
            return vec![self];
        }
        let below = self.children().map(Self::focus_path).find(|path| !path.is_empty());
        below.map_or_else(Vec::new, |path| [vec![self], path].concat())
    }

    /// The nearest tabs or stack around the focused window, and the position of the one in front.
    pub fn group(&self) -> Option<(&Self, usize)> {
        let path = self.focus_path();
        path.windows(2).rev().find_map(|pair| {
            let (group, child) = (pair[0], pair[1]);
            let index = group.nodes.iter().position(|node| node.id == child.id)?;
            (group.is_group() && group.nodes.len() > 1).then_some((group, index))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_the_group_around_the_focused_window() {
        let reply = r#"{"id":1,"type":"workspace","name":"w","layout":"splith","focus":[3,2],"nodes":[
          {"id":2,"name":"a","app_id":"kitty","pid":7,"layout":"none","visible":true},
          {"id":3,"name":null,"layout":"tabbed","focus":[5,4],"nodes":[
            {"id":4,"name":"b","pid":8,"layout":"none"},
            {"id":5,"name":null,"layout":"splitv","focus":[7,6],"nodes":[
              {"id":6,"name":"c","pid":9,"layout":"none","focused":true},
              {"id":7,"name":"d","pid":9,"layout":"none"}]}]}]}"#;
        let tree = Node::parse(reply).unwrap();
        let (group, index) = tree.group().unwrap();
        assert_eq!((group.id, index), (3, 1));
        assert_eq!(group.nodes[1].front().unwrap().id, 7);
        assert_eq!(tree.windows().len(), 4);
    }
}
