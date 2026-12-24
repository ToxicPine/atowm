//! A workspace that no monitor shows. The atowm plugin says where its windows are and passes
//! input to them, without moving the pointer or the focus of the person at the desk.
use super::{capture::grim, monitor::Rect, overview::caption};
use crate::process::run;
use anyhow::{Context, Result, bail, ensure};
use futures_util::future::join_all;
use image::{Rgb, RgbImage, imageops};
use serde::Deserialize;

#[derive(Clone, Copy, Default, Deserialize)]
struct Area {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
}

#[derive(Deserialize)]
struct Node {
    id: u64,
    name: Option<String>,
    layout: String,
    rect: Area,
    #[serde(default)]
    deco_rect: Area,
    #[serde(default)]
    fullscreen_mode: u8,
    nodes: Vec<Node>,
    floating_nodes: Vec<Node>,
    /// Most recent first.
    focus: Vec<u64>,
}

impl Node {
    fn leaf(&self) -> bool {
        self.layout == "none"
    }

    fn recent(&self) -> Option<&Self> {
        self.focus
            .iter()
            .find_map(|id| self.nodes.iter().find(|node| node.id == *id))
            .or(self.nodes.first())
    }

    fn window(&self) -> Option<&Self> {
        if self.leaf() {
            Some(self)
        } else {
            self.recent()?.window()
        }
    }
}

struct Pane {
    window: u64,
    area: Area,
}

struct Tab {
    window: u64,
    area: Area,
    title: String,
    front: bool,
}

#[derive(Debug, PartialEq)]
pub(super) enum Hit {
    /// A point inside a window.
    Window(u64, (u32, u32)),
    Tab(u64),
}

pub(super) struct Workspace {
    name: String,
    area: Area,
    /// What can be seen, from back to front.
    panes: Vec<Pane>,
    tabs: Vec<Tab>,
    recent: Option<u64>,
}

async fn ask(words: &[&str]) -> Result<String> {
    let reply = run("hyprctl", &[&["atowm"], words].concat()).await?;
    if let Some(problem) = reply.strip_prefix("error: ") {
        bail!("{problem}");
    }
    Ok(reply)
}

/// Only the atowm plugin can reach windows that nobody sees.
pub(super) async fn supported() -> bool {
    ask(&["renderer"])
        .await
        .is_ok_and(|reply| matches!(reply.as_str(), "hardware" | "software"))
}

impl Workspace {
    pub(super) async fn read(name: &str) -> Result<Self> {
        Self::parse(name, &ask(&["tree", name]).await?)
    }

    fn parse(name: &str, tree: &str) -> Result<Self> {
        let root: Node = serde_json::from_str(tree).context("Invalid workspace layout")?;
        ensure!(
            root.rect.width > 0 && root.rect.height > 0,
            "This workspace is gone"
        );
        let mut workspace = Self {
            name: name.to_owned(),
            area: root.rect,
            panes: Vec::new(),
            tabs: Vec::new(),
            recent: root.window().map(|node| node.id),
        };
        let mut covering = Vec::new();
        workspace.visit(&root, &mut covering);
        for node in &root.floating_nodes {
            workspace.recent.get_or_insert(node.id);
            workspace.panes.push(Pane {
                window: node.id,
                area: node.rect,
            });
        }
        workspace.panes.extend(covering);
        Ok(workspace)
    }

    fn visit(&mut self, parent: &Node, covering: &mut Vec<Pane>) {
        let grouped = matches!(parent.layout.as_str(), "tabbed" | "stacked");
        let recent = parent.recent().map(|node| node.id);
        for node in &parent.nodes {
            let front = !grouped || recent == Some(node.id);
            if node.deco_rect.width > 0
                && let Some(window) = node.window()
            {
                self.tabs.push(Tab {
                    window: window.id,
                    area: Area {
                        x: parent.rect.x + node.deco_rect.x,
                        y: parent.rect.y + node.deco_rect.y,
                        ..node.deco_rect
                    },
                    title: window.name.clone().unwrap_or_default(),
                    front,
                });
            }
            if !front {
                continue;
            }
            if !node.leaf() {
                self.visit(node, covering);
                continue;
            }
            let pane = Pane {
                window: node.id,
                area: node.rect,
            };
            if node.fullscreen_mode > 0 {
                covering.push(pane);
            } else {
                self.panes.push(pane);
            }
        }
    }

    pub(super) fn rect(&self) -> Rect {
        let Area {
            x,
            y,
            width,
            height,
        } = self.area;
        (x, y, width, height)
    }

    /// What is at a point of a picture with this size.
    pub(super) fn at(&self, (x, y): (u32, u32), (width, height): (u32, u32)) -> Option<Hit> {
        let along = |at: u32, extent: u32, length: u32| {
            (f64::from(at) * f64::from(length) / f64::from(extent.max(1))) as i32
        };
        let x = self.area.x + along(x, width, self.area.width);
        let y = self.area.y + along(y, height, self.area.height);
        let inside = |area: Area| {
            let (x, y) = (
                u32::try_from(x - area.x).ok()?,
                u32::try_from(y - area.y).ok()?,
            );
            (x < area.width && y < area.height).then_some((x, y))
        };
        self.panes
            .iter()
            .rev()
            .find_map(|pane| Some(Hit::Window(pane.window, inside(pane.area)?)))
            .or_else(|| {
                self.tabs
                    .iter()
                    .find_map(|tab| inside(tab.area).map(|_| Hit::Tab(tab.window)))
            })
    }

    /// The window that takes keys: the wanted one, or else the one used last.
    pub(super) fn typing(&self, wanted: Option<u64>) -> Result<u64> {
        wanted
            .filter(|id| self.panes.iter().any(|pane| pane.window == *id))
            .or(self.recent)
            .context("This workspace has no windows")
    }

    pub(super) async fn send(&self, window: u64, gesture: &[&str]) -> Result<()> {
        self.request("input", window, gesture).await
    }

    pub(super) async fn show_tab(&self, window: u64) -> Result<()> {
        self.request("window", window, &["front"]).await
    }

    async fn request(&self, command: &str, window: u64, words: &[&str]) -> Result<()> {
        // A workspace that extends over several monitors has a part named `NAME@MONITOR` on each.
        let whole = self.name.split('@').next().unwrap_or(&self.name);
        let window = window.to_string();
        ask(&[&[command, whole, &window], words].concat()).await?;
        Ok(())
    }

    pub(super) async fn picture(&self, (width, height): (u32, u32)) -> Result<RgbImage> {
        let scale = f64::from(width) / f64::from(self.area.width);
        let place = |area: Area| {
            let length = |n: u32| ((f64::from(n) * scale).round() as u32).max(1);
            (
                (f64::from(area.x - self.area.x) * scale).round() as i64,
                (f64::from(area.y - self.area.y) * scale).round() as i64,
                (length(area.width), length(area.height)),
            )
        };
        let windows = join_all(self.panes.iter().map(async |pane| {
            let (x, y, size) = place(pane.area);
            // The window draws until some time after the last request, for the next picture.
            let awake = self.request("window", pane.window, &["wake"]);
            let id = format!("{:x}", pane.window);
            let target = ["-T", &id];
            let (_, window) = tokio::try_join!(awake, grim(&target, scale, size))?;
            anyhow::Ok((x, y, window))
        }))
        .await;
        let mut picture = RgbImage::from_pixel(width, height, Rgb([24, 24, 24]));
        for tab in &self.tabs {
            let (x, y, size) = place(tab.area);
            imageops::replace(&mut picture, &caption(&tab.title, size, tab.front)?, x, y);
        }
        // A window can close between the two requests.
        for (x, y, window) in windows.into_iter().flatten() {
            imageops::replace(&mut picture, &window, x, y);
        }
        Ok(picture)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn points_find_the_window_in_front_or_a_tab() -> Result<()> {
        let window = |id: u64, x: i32, w: u32, tab: i32| {
            let title = if tab < 0 { 0 } else { 400 };
            format!(
                r#"{{"id":{id},"name":"w{id}","layout":"none","rect":{{"x":{x},"y":128,"width":{w},"height":572}},
                "deco_rect":{{"x":{},"y":0,"width":{title},"height":28}},"nodes":[],"floating_nodes":[],"focus":[]}}"#,
                tab.max(0)
            )
        };
        let tree = format!(
            r#"{{"id":1,"name":"w","layout":"splith","rect":{{"x":200,"y":100,"width":1600,"height":600}},"focus":[2,30],
            "nodes":[{{"id":2,"name":null,"layout":"tabbed","rect":{{"x":200,"y":100,"width":800,"height":600}},
            "nodes":[{},{}],"floating_nodes":[],"focus":[21,20]}},{}],
            "floating_nodes":[{{"id":40,"name":"f","layout":"none","rect":{{"x":900,"y":300,"width":200,"height":100}},
            "nodes":[],"floating_nodes":[],"focus":[]}}]}}"#,
            window(20, 200, 800, 0),
            window(21, 200, 800, 400),
            window(30, 1000, 800, -1)
        );
        let workspace = Workspace::parse("w", &tree)?;
        let at = |x, y| workspace.at((x, y), (800, 300));
        assert_eq!(at(10, 100), Some(Hit::Window(21, (20, 172))));
        assert_eq!(at(10, 5), Some(Hit::Tab(20)));
        assert_eq!(at(210, 5), Some(Hit::Tab(21)));
        assert_eq!(at(360, 110), Some(Hit::Window(40, (20, 20))));
        assert_eq!(at(500, 110), Some(Hit::Window(30, (200, 192))));
        assert_eq!(at(500, 5), None);
        // A window in a hidden tab can't take keys.
        assert_eq!(workspace.typing(Some(20))?, 21);
        assert_eq!(workspace.typing(Some(30))?, 30);
        Ok(())
    }
}
