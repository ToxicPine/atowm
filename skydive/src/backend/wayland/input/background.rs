//! Commands for a workspace that no monitor shows. Each one is a complete gesture in one window,
//! so nothing stays pressed and the person's own pointer and focus don't move.
use super::WaylandInput;
use crate::{
    backend::{
        input::clicks,
        keys,
        wayland::workspace::{Hit, Workspace},
    },
    cursor::Cursor,
    protocol::Screen,
};
use anyhow::{Context, Result, bail, ensure};
use serde_json::Value;

/// The most keys that the plugin takes at once.
const KEYS: usize = 256;

fn combination(key: &str, mods: &[String]) -> Result<String> {
    let mask = keys::mask(mods)?;
    ensure!(
        mask & keys::SUPER_MASK == 0,
        "Super shortcuts work only on a monitor"
    );
    let prefix = |bit: u32, name| if mask & bit != 0 { name } else { "" };
    Ok([
        prefix(4, "Ctrl+"),
        prefix(8, "Alt+"),
        prefix(1, "Shift+"),
        &keys::xkb_key(key),
    ]
    .concat())
}

impl WaylandInput {
    pub(super) async fn background(&mut self, name: &str, kind: &str, cmd: &Value) -> Result<()> {
        let workspace = Workspace::read(name).await?;
        let overview = self.monitor.overview.as_ref().context("Missing overview")?;
        let (width, height) = overview.fit(workspace.rect());
        let area = Screen {
            width,
            height,
            ..self.monitor.screen
        };
        let at = |cursor: Cursor| {
            workspace
                .at((cursor.x, cursor.y), (width, height))
                .context("There is no window here")
        };
        match kind {
            "computer.move" => self.cursor = self.cursor.resolve(cmd, area, false)?,
            "computer.click" => {
                self.cursor = self.cursor.resolve(cmd, area, false)?;
                let button = cmd["button"].as_str().unwrap_or("left");
                keys::button(button)?;
                let count = clicks(cmd)?.to_string();
                match at(self.cursor)? {
                    Hit::Tab(window) => {
                        workspace.show_tab(window).await?;
                        self.typing = Some(window);
                    }
                    Hit::Window(window, (x, y)) => {
                        let (x, y) = (x.to_string(), y.to_string());
                        workspace
                            .send(window, &["click", &x, &y, button, &count])
                            .await?;
                        self.typing = Some(window);
                    }
                }
            }
            "computer.drag" => {
                let button = cmd["button"].as_str().unwrap_or("left");
                keys::button(button)?;
                let from = cmd.get("from").unwrap_or(&Value::Null);
                let start = self.cursor.resolve(from, area, false)?;
                let end = start.resolve(cmd.get("to").unwrap_or(cmd), area, false)?;
                let (Hit::Window(window, from), Hit::Window(other, to)) = (at(start)?, at(end)?)
                else {
                    bail!("Tabs can only be clicked");
                };
                ensure!(window == other, "A drag has to stay in one window");
                let [x, y, to_x, to_y] = [from.0, from.1, to.0, to.1].map(|n| n.to_string());
                workspace
                    .send(window, &["drag", &x, &y, &to_x, &to_y, button])
                    .await?;
                self.cursor = end;
                self.typing = Some(window);
            }
            "computer.scroll" => {
                let Hit::Window(window, (x, y)) = at(self.cursor)? else {
                    bail!("There is nothing to scroll here");
                };
                let (dx, dy) = keys::scroll(cmd);
                let (x, y) = (x.to_string(), y.to_string());
                for (steps, back, forward) in [(dx, "right", "left"), (dy, "down", "up")] {
                    if steps != 0 {
                        let direction = if steps < 0 { back } else { forward };
                        let steps = steps.unsigned_abs().to_string();
                        workspace
                            .send(window, &["scroll", &x, &y, direction, &steps])
                            .await?;
                    }
                }
            }
            "computer.hold" | "computer.release" => {
                let key = ["key", "character"]
                    .iter()
                    .find_map(|field| cmd[*field].as_str().filter(|key| !key.is_empty()));
                let held = key.map(str::to_ascii_lowercase);
                if kind == "computer.release" {
                    self.modifiers
                        .retain(|name| held.as_ref().is_some_and(|held| held != name));
                } else {
                    let held = held.filter(|_| cmd["button"].as_str().is_none_or(str::is_empty));
                    let held = held.context("Buttons can only be held on a monitor")?;
                    keys::modifier(&held).context("Only modifiers can be held here")?;
                    if !self.modifiers.contains(&held) {
                        self.modifiers.push(held);
                    }
                }
            }
            "computer.press" => {
                let key = cmd["character"].as_str().or_else(|| cmd["key"].as_str());
                let key = combination(key.context("Missing key")?, &self.modifiers)?;
                self.type_into(&workspace, &[key]).await?;
            }
            "computer.hotkey" => {
                ensure!(
                    cmd["name"].as_str().is_none(),
                    "Desktop shortcuts work only on a monitor"
                );
                let held: Vec<String> = serde_json::from_value(cmd["keys"].clone())?;
                let (key, mods) = held.split_last().context("Empty hotkey")?;
                self.type_into(&workspace, &[combination(key, mods)?])
                    .await?;
            }
            "computer.text" => {
                let text = cmd["text"].as_str().context("Missing text")?;
                ensure!(!text.contains('\0'), "Invalid text");
                let text = text.replace("\r\n", "\n");
                let names: Vec<_> = text
                    .chars()
                    .map(|key| keys::xkb_key(key.encode_utf8(&mut [0; 4])))
                    .collect();
                for keys in names.chunks(KEYS) {
                    self.type_into(&workspace, keys).await?;
                }
            }
            "computer.inspect" => println!("[COMMAND OUTPUT] workspace={name}"),
            _ => bail!("Unsupported command: {kind}"),
        }
        Ok(())
    }

    async fn type_into(&self, workspace: &Workspace, keys: &[String]) -> Result<()> {
        let mut gesture = vec!["key"];
        gesture.extend(keys.iter().map(String::as_str));
        workspace
            .send(workspace.typing(self.typing)?, &gesture)
            .await
    }
}
