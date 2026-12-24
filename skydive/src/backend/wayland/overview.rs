//! One picture of everything a Hyprland session shares. A large view fills the top left, and a
//! column on the right has a thumbnail of each monitor and, if wanted, of each hidden workspace.
//! Clicking a thumbnail changes the large view and leaves the desktop alone.
use super::{
    capture::grim,
    monitor::{DisplayTarget, Monitor, Rect},
    workspace::{self, Workspace},
};
use crate::{
    backend::display::Compositor,
    cursor::Cursor,
    frame::VideoFrame,
    ink::{Color, TextBlock},
    options::{Monitors, Options},
    process::run,
    protocol::Screen,
};
use anyhow::{Context, Result, ensure};
use cosmic_text::Weight;
use image::{Rgb, RgbImage, imageops};
use serde_json::Value;
use std::{
    collections::{BTreeMap, HashMap},
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use tiny_skia::Pixmap;
use tokio::{
    io::{AsyncBufReadExt, BufReader},
    sync::watch,
    time::{sleep, timeout},
};

const HEIGHT: u32 = 720;
const COLUMN: u32 = 240;
const GAP: u32 = 8;
const LABEL: u32 = 20;
const MOST: usize = 16;
/// How old a thumbnail gets before it is taken again.
const STALE: Duration = Duration::from_secs(1);

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub(crate) enum Place {
    Monitor(String),
    Workspace(String),
}

#[derive(Clone, Debug, PartialEq)]
struct Spot {
    place: Place,
    label: String,
    /// Only for monitors. Windows can move a workspace's own area at any time.
    rect: Option<Rect>,
}

struct Scope {
    /// The only monitor to share, or all of them.
    monitor: Option<String>,
    workspaces: bool,
}

struct Thumbnail {
    taken: Instant,
    image: Option<RgbImage>,
}

#[derive(Clone)]
pub struct Overview {
    spots: Vec<Spot>,
    active: usize,
    /// The width of the large view.
    width: u32,
    scope: Arc<Scope>,
    thumbnails: Arc<Mutex<HashMap<Place, Thumbnail>>>,
}

/// The largest size with this shape that fits.
fn fit((width, height): (u32, u32), (most_width, most_height): (u32, u32)) -> (u32, u32) {
    let scale = (f64::from(most_width) / f64::from(width.max(1)))
        .min(f64::from(most_height) / f64::from(height.max(1)));
    let length = |n: u32| ((f64::from(n) * scale).round() as u32).max(1);
    (length(width), length(height))
}

/// One line of text on a plain bar.
pub(super) fn caption(text: &str, (width, height): (u32, u32), front: bool) -> Result<RgbImage> {
    let mut bar = Pixmap::new(width, height).context("Invalid caption size")?;
    let (back, ink) = if front {
        (Color(0.21, 0.52, 0.89, 1.0), Color(1.0, 1.0, 1.0, 1.0))
    } else {
        (Color(0.19, 0.19, 0.2, 1.0), Color(0.85, 0.85, 0.85, 1.0))
    };
    bar.fill(back.to_skia());
    if height >= 8 && !text.trim().is_empty() {
        let line: String = text.chars().take(80).collect();
        let size = (f64::from(height) * 0.65).min(14.0);
        // Everything after the first line falls outside the bar.
        let block = TextBlock::with_weight(&line, size, width as i32 - 8, Weight::NORMAL)?;
        let line_height = block.height / block.line_count().max(1) as i32;
        block.draw(&mut bar, 4, (height as i32 - line_height) / 2, ink)?;
    }
    let pixels = bar.pixels().iter();
    let rgb = pixels
        .flat_map(|p| [p.red(), p.green(), p.blue()])
        .collect();
    RgbImage::from_raw(width, height, rgb).context("Invalid caption size")
}

/// What there is to see, and which monitor the person uses. A workspace that is in the large view
/// stays there when a monitor starts to show it.
fn survey(
    monitors: &Value,
    clients: Option<&Value>,
    scope: &Scope,
    kept: Option<&Place>,
) -> Result<(Vec<Spot>, usize)> {
    let monitors: Vec<_> = monitors
        .as_array()
        .context("No Hyprland outputs")?
        .iter()
        .filter(|m| m["disabled"] != true && m["mirrorOf"].as_str().is_none_or(|of| of == "none"))
        .collect();
    let mut spots = Vec::new();
    let mut focused = 0;
    for monitor in &monitors {
        let (name, rect) = Monitor::hyprland_rect(monitor)?;
        if scope.monitor.as_ref().is_some_and(|only| only != name) {
            continue;
        }
        let used = monitor["focused"] == true;
        if used {
            focused = spots.len();
        }
        spots.push(Spot {
            place: Place::Monitor(name.to_owned()),
            label: format!("{name}{}", if used { " (user)" } else { "" }),
            rect: Some(rect),
        });
    }
    ensure!(!spots.is_empty(), "No monitor to share");
    let shown: Vec<_> = monitors
        .iter()
        .flat_map(|m| {
            [
                &m["activeWorkspace"]["name"],
                &m["specialWorkspace"]["name"],
            ]
        })
        .filter_map(Value::as_str)
        .collect();
    // In the order of their IDs, so that thumbnails stay where they are while windows come and go.
    let mut hidden = BTreeMap::new();
    for client in clients.and_then(Value::as_array).into_iter().flatten() {
        let (Some(id), Some(name)) = (
            client["workspace"]["id"].as_i64(),
            client["workspace"]["name"].as_str(),
        ) else {
            continue;
        };
        let kept = kept == Some(&Place::Workspace(name.to_owned()));
        if client["mapped"] != true || shown.contains(&name) && !kept {
            continue;
        }
        let recent = client["focusHistoryID"].as_i64().unwrap_or(i64::MAX);
        let label = ["class", "title"].map(|key| client[key].as_str().unwrap_or_default());
        let found = hidden
            .entry(id.unsigned_abs())
            .or_insert((recent, name, label));
        if recent < found.0 {
            *found = (recent, name, label);
        }
    }
    let room = MOST.saturating_sub(spots.len());
    spots.extend(
        hidden
            .into_values()
            .take(room)
            .map(|(_, name, [class, title])| Spot {
                place: Place::Workspace(name.to_owned()),
                label: format!("{class}: {title}"),
                rect: None,
            }),
    );
    Ok((spots, focused))
}

async fn list(what: &str) -> Result<Value> {
    let data = run("hyprctl", &[what, "-j"]).await?;
    serde_json::from_str(&data).with_context(|| format!("Invalid Hyprland {what}"))
}

impl Scope {
    async fn clients(&self) -> Result<Option<Value>> {
        Ok(if self.workspaces {
            Some(list("clients").await?)
        } else {
            None
        })
    }
}

impl Overview {
    /// None if one monitor is all there is to share.
    pub(super) async fn open(opts: &Options, monitors: &Value) -> Result<Option<Self>> {
        let chosen = opts.monitors();
        let mut workspaces = opts.hidden_workspaces();
        if workspaces && !workspace::supported().await {
            tracing::warn!("Only an atowm session can share hidden workspaces");
            workspaces = false;
        }
        if chosen != Monitors::All && !workspaces {
            return Ok(None);
        }
        let start = Monitor::hyprland(monitors, &chosen)?;
        let scope = Scope {
            monitor: if chosen == Monitors::All {
                None
            } else {
                start.output.clone()
            },
            workspaces,
        };
        let clients = scope.clients().await?;
        let (spots, active) = survey(monitors, clients.as_ref(), &scope, None)?;
        if spots.len() < 2 && !workspaces {
            return Ok(None);
        }
        Ok(Some(Self {
            spots,
            active,
            width: start.screen.width,
            scope: Arc::new(scope),
            thumbnails: Arc::default(),
        }))
    }

    fn spot(&self) -> &Spot {
        &self.spots[self.active]
    }

    /// The hidden workspace in the large view.
    pub(super) fn workspace(&self) -> Option<&str> {
        match &self.spot().place {
            Place::Workspace(name) => Some(name),
            Place::Monitor(_) => None,
        }
    }

    pub(super) fn place(&self) -> &Place {
        &self.spot().place
    }

    /// The part of the picture that shows an area of the desktop.
    pub(super) fn fit(&self, (_, _, width, height): Rect) -> (u32, u32) {
        fit((width, height), (self.width, HEIGHT))
    }

    /// Input goes to the output in the large view, if there is one.
    pub(super) fn monitor(self) -> Result<Monitor> {
        let mut monitor = match self.spot() {
            Spot {
                place: Place::Monitor(name),
                rect: Some(rect),
                ..
            } => Monitor::whole_output(Compositor::Hyprland, name, *rect)?,
            _ => Monitor::default_for(Compositor::Hyprland),
        };
        monitor.screen = Screen {
            width: self.width + GAP + COLUMN,
            height: HEIGHT,
            ink: false,
        };
        monitor.overview = Some(self);
        Ok(monitor)
    }

    fn cell(&self, index: usize) -> (u32, u32, (u32, u32)) {
        let columns = if self.spots.len() > 6 { 2 } else { 1 };
        let rows = self.spots.len().div_ceil(columns) as u32;
        let width = (COLUMN - (columns as u32 - 1) * GAP) / columns as u32;
        let height = (HEIGHT / rows).min(width * 9 / 16 + LABEL + GAP) - GAP;
        let (row, column) = ((index / columns) as u32, (index % columns) as u32);
        (
            self.width + GAP + column * (width + GAP),
            row * (height + GAP),
            (width, height),
        )
    }

    /// The thumbnail at a point, or None inside the large view.
    pub(super) fn thumbnail(&self, Cursor { x, y }: Cursor) -> Result<Option<Place>> {
        if x < self.width {
            return Ok(None);
        }
        let hit = (0..self.spots.len()).find(|index| {
            let (left, top, (width, height)) = self.cell(*index);
            (left..left + width).contains(&x) && (top..top + height).contains(&y)
        });
        let index = hit.context("There is no thumbnail here")?;
        Ok(Some(self.spots[index].place.clone()))
    }

    pub(super) fn showing(&self, place: &Place) -> Option<Self> {
        let active = self.spots.iter().position(|spot| spot.place == *place)?;
        Some(Self {
            active,
            ..self.clone()
        })
    }

    pub(super) fn describe(&self) -> String {
        let workspaces = self.scope.workspaces;
        let mut text = format!(
            "\nThe image has two parts. The large view (x 0..{}, y 0..{HEIGHT}) shows one monitor{} at a time. The column to its right has a labelled thumbnail of each{}. A blue label marks the one in the large view, and (user) marks the monitor the user is on. Click a thumbnail to change the large view. This doesn't move the user's pointer or change what their monitors show. Wait for the next image before you do anything else, and work only in the large view. Thumbnails update slowly.",
            self.width,
            if workspaces { " or workspace" } else { "" },
            if workspaces {
                " monitor and of each workspace that no monitor shows"
            } else {
                ""
            },
        );
        if workspaces {
            text.push_str(" You can work in a workspace that no monitor shows while the user does something else. Click its windows to type in them, and its tabs to bring them forward. It has no pointer to hover or hold, no Super shortcuts, no app launcher and no drawing tools. Input fails while the user is in the same app. Show the user's monitor again when you finish there, and before you answer with ink.");
        }
        text
    }

    pub(super) async fn frame(&self) -> Result<VideoFrame> {
        let spot = self.spot();
        let stale = {
            let thumbnails = self.thumbnails.lock().unwrap();
            let age = |spot: &Spot| {
                thumbnails
                    .get(&spot.place)
                    .map_or(Duration::MAX, |last| last.taken.elapsed())
            };
            let others = self.spots.iter().filter(|other| *other != spot);
            others
                .max_by_key(|spot| age(spot))
                .filter(|spot| age(spot) > STALE)
                .cloned()
        };
        let cell = |(width, height): (u32, u32)| (width, height - LABEL);
        let room = cell(self.cell(0).2);
        let (view, thumbnail) = tokio::join!(spot.picture((self.width, HEIGHT)), async {
            let spot = stale?;
            // Never hold up the large view for a thumbnail.
            let taken = timeout(Duration::from_millis(500), spot.picture(room)).await;
            Some((spot.place, taken.ok().and_then(Result::ok)))
        });
        let view = view?;
        let overview = self.clone();
        tokio::task::spawn_blocking(move || overview.compose(&view, thumbnail)).await?
    }

    fn compose(
        &self,
        view: &RgbImage,
        thumbnail: Option<(Place, Option<RgbImage>)>,
    ) -> Result<VideoFrame> {
        let mut picture = RgbImage::new(self.width + GAP + COLUMN, HEIGHT);
        imageops::replace(&mut picture, view, 0, 0);
        let mut thumbnails = self.thumbnails.lock().unwrap();
        thumbnails.retain(|place, _| self.spots.iter().any(|spot| spot.place == *place));
        let (_, _, (width, height)) = self.cell(0);
        let (small_width, small_height) = fit(view.dimensions(), (width, height - LABEL));
        let own = imageops::thumbnail(view, small_width, small_height);
        for (place, image) in thumbnail
            .into_iter()
            .chain([(self.spot().place.clone(), Some(own))])
        {
            let taken = Instant::now();
            let image = image.or_else(|| thumbnails.remove(&place)?.image);
            thumbnails.insert(place, Thumbnail { taken, image });
        }
        for (index, spot) in self.spots.iter().enumerate() {
            let (x, y, (width, height)) = self.cell(index);
            let label = caption(&spot.label, (width, LABEL), index == self.active)?;
            imageops::replace(&mut picture, &label, x.into(), y.into());
            let empty = || RgbImage::from_pixel(width, height - LABEL, Rgb([48, 48, 48]));
            let image = thumbnails.get(&spot.place).and_then(|t| t.image.as_ref());
            let (x, y) = (i64::from(x), i64::from(y + LABEL));
            match image {
                Some(image) => imageops::replace(&mut picture, image, x, y),
                None => imageops::replace(&mut picture, &empty(), x, y),
            }
        }
        VideoFrame::from_rgb_image(picture)
    }

    /// The same view of a desktop that has changed, and whether commands for the last picture could
    /// now reach something else. If the view is gone, show the monitor that the person uses.
    fn updated(&self, (spots, focused): (Vec<Spot>, usize)) -> Option<(Self, bool)> {
        if spots == self.spots {
            return None;
        }
        let active = spots.iter().position(|s| s.place == *self.place());
        let layout = |spots: &[Spot]| -> Vec<_> {
            spots.iter().map(|s| (s.place.clone(), s.rect)).collect()
        };
        let moved = layout(&spots) != layout(&self.spots);
        let updated = Self {
            spots,
            active: active.unwrap_or(focused),
            ..self.clone()
        };
        Some((updated, moved))
    }

    async fn refresh(display: &watch::Sender<Option<DisplayTarget>>) -> Result<()> {
        let current = || display.borrow().as_ref()?.monitor.overview.clone();
        let Some(overview) = current() else {
            return Ok(());
        };
        let (monitors, clients) = tokio::try_join!(list("monitors"), overview.scope.clients())?;
        let kept = Some(overview.place());
        let found = survey(&monitors, clients.as_ref(), &overview.scope, kept)?;
        display.send_if_modified(|target| {
            let Some(target) = target else { return false };
            let overview = target.monitor.overview.as_ref();
            let Some((updated, moved)) = overview.and_then(|o| o.updated(found)) else {
                return false;
            };
            match updated.monitor() {
                Ok(monitor) => {
                    target.epoch += u64::from(moved);
                    target.monitor = Arc::new(monitor);
                    true
                }
                Err(error) => {
                    crate::failure::report("showing the desktop layout", None, &error);
                    false
                }
            }
        });
        Ok(())
    }

    /// Keep up with windows, workspaces and monitors for as long as the session shares them.
    pub(super) async fn follow(display: watch::Sender<Option<DisplayTarget>>) -> Result<()> {
        const RELEVANT: &[&str] = &[
            "monitoradded",
            "monitorremoved",
            "configreloaded",
            "workspace",
            "focusedmon",
            "activespecial",
            "openwindow",
            "closewindow",
            "movewindow",
            "windowtitle",
        ];
        let path = crate::environment::get().display.hyprland_events.as_deref();
        let path = path.context("No Hyprland event socket")?;
        let events = tokio::net::UnixStream::connect(path)
            .await
            .context("Connecting to Hyprland events")?;
        let mut lines = BufReader::new(events).lines();
        let mut changed = true;
        loop {
            tokio::select! {
                line = lines.next_line() => {
                    let line = line?.context("Hyprland closed its event socket")?;
                    let name = line.split(">>").next().unwrap_or_default();
                    changed |= RELEVANT.contains(&name.trim_end_matches("v2"));
                }
                // One look for a burst of events.
                _ = sleep(Duration::from_millis(200)), if changed => {
                    changed = false;
                    if let Err(error) = Self::refresh(&display).await {
                        crate::failure::report("reading the desktop layout", None, &error);
                    }
                }
            }
        }
    }
}

impl Spot {
    async fn picture(&self, most: (u32, u32)) -> Result<RgbImage> {
        match &self.place {
            Place::Monitor(name) => {
                let (_, _, width, height) = self.rect.context("Missing monitor size")?;
                let size = fit((width, height), most);
                let scale = f64::from(size.1) / f64::from(height);
                grim(&["-c", "-o", name], scale, size).await
            }
            Place::Workspace(name) => {
                let workspace = Workspace::read(name).await?;
                let (_, _, width, height) = workspace.rect();
                workspace.picture(fit((width, height), most)).await
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn monitor(name: &str, id: i64, focused: bool, shown: &str) -> Value {
        json!({"name":name,"id":id,"focused":focused,"width":1920,"height":1080,"x":id*1920,"y":0,
            "activeWorkspace":{"id":1,"name":shown},"specialWorkspace":{"id":0,"name":""}})
    }

    fn client(id: i64, workspace: &str, recent: i64) -> Value {
        json!({"mapped":true,"class":"app","title":format!("{workspace}{recent}"),
            "focusHistoryID":recent,"workspace":{"id":id,"name":workspace}})
    }

    #[test]
    fn a_change_of_the_desktop_keeps_the_view_until_it_is_gone() -> Result<()> {
        let scope = Scope {
            monitor: None,
            workspaces: true,
        };
        let monitors = json!([
            monitor("DP-1", 0, false, "one"),
            monitor("DP-2", 1, true, "two")
        ]);
        let clients = json!([
            client(-9, "far", 3),
            client(4, "near", 2),
            client(4, "near", 1),
            client(1, "one", 0),
        ]);
        let (spots, active) = survey(&monitors, Some(&clients), &scope, None)?;
        let labels: Vec<_> = spots.iter().map(|spot| spot.label.as_str()).collect();
        assert_eq!(labels, ["DP-1", "DP-2 (user)", "app: near1", "app: far3"]);
        assert_eq!(active, 1);

        let overview = Overview {
            spots,
            active,
            width: 1280,
            scope: Arc::new(scope),
            thumbnails: Arc::default(),
        };
        let near = Place::Workspace("near".into());
        let view = overview.showing(&near).context("near")?;
        let look = |monitors: &Value, clients: &Value| {
            survey(monitors, Some(clients), &view.scope, Some(view.place()))
        };
        // A monitor starts to show it, and its thumbnail stays.
        let shown = json!([
            monitor("DP-1", 0, false, "near"),
            monitor("DP-2", 1, true, "two")
        ]);
        let (next, moved) = view.updated(look(&shown, &clients)?).context("changed")?;
        assert_eq!((next.place(), moved), (&near, true));
        // Its last window closes, so the person's monitor comes back.
        let rest = json!([client(-9, "far", 3)]);
        let (next, moved) = view.updated(look(&monitors, &rest)?).context("changed")?;
        assert_eq!((next.active, moved), (1, true));
        // Pending commands stay valid if only a title changes.
        let renamed = json!([
            client(-9, "far", 3),
            client(4, "near", 0),
            client(1, "one", 5)
        ]);
        let (next, moved) = view
            .updated(look(&monitors, &renamed)?)
            .context("changed")?;
        assert_eq!((next.place(), moved), (&near, false));
        assert!(next.updated(look(&monitors, &renamed)?).is_none());
        Ok(())
    }
}
