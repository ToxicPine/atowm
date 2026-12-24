//! Cameras in PipeWire: whether applications can use them, and whether one does. The desktop portal
//! shares the screen in the same way, so this reports that too.

use crate::{
    Reading, State,
    bus::{self, Bus, Error, Method, Reader, Service, interface},
    process,
};
use anyhow::{Context, Result};
use gio::prelude::*;
use serde_json::Value;
use std::{
    collections::HashMap,
    fs,
    io::ErrorKind,
    path::{Path, PathBuf},
    time::Duration,
};
use zbus::OwnedObjectPath;

const SYSTEMD: Service = Service { bus: Bus::Session, name: "org.freedesktop.systemd1", start: true };
const MANAGER: &str = "/org/freedesktop/systemd1";
const UNIT: &str = "/org/freedesktop/systemd1/unit/atowm_2dcamera_2eservice";
const SUBSCRIBE: Method<()> = Method::new("org.freedesktop.systemd1.Manager", "Subscribe");
const START: Method<(&str,), OwnedObjectPath> = Method::new("org.freedesktop.systemd1.Unit", "Start");
const STOP: Method<(&str,), OwnedObjectPath> = Method::new("org.freedesktop.systemd1.Unit", "Stop");
const RETRY: Duration = Duration::from_secs(5);

interface! {
    Unit: "org.freedesktop.systemd1.Unit" { load: String = "LoadState", active: String = "ActiveState" }
}

#[derive(Clone, Default)]
pub struct Camera {
    /// Whether applications can use the cameras. Unavailable without the user service.
    pub enabled: State<Reading<bool>>,
    /// Whether an application uses one now.
    pub live: State<Reading<bool>>,
    /// Whether an application receives the screen through the desktop portal.
    pub screen: State<bool>,
    /// systemd checks this file whenever the service would start on its own.
    switch: PathBuf,
}

impl Camera {
    /// `state` is the folder that keeps the choice.
    pub fn follow(state: &Path) -> Self {
        let this = Self { switch: state.join("camera-disabled"), ..Self::default() };
        let enabled = this.enabled.clone();
        bus::follow(SYSTEMD, read, move |reading| enabled.set(reading));
        let (live, screen) = (this.live.clone(), this.screen.clone());
        glib::spawn_future_local(async move {
            loop {
                let ended = watch(&live, &screen).await.err();
                screen.set(false);
                live.set(Reading::Failed(ended.map_or_else(String::new, |error| format!("{error:#}"))));
                glib::timeout_future(RETRY).await;
            }
        });
        this
    }

    /// The service applies the choice now. The file keeps it after a restart.
    pub async fn enable(&self, on: bool) -> Result<()> {
        let switch = &self.switch;
        if on {
            // The service does not start while the file is there.
            match fs::remove_file(switch) {
                Err(error) if error.kind() != ErrorKind::NotFound => return Err(error.into()),
                _ => {}
            }
            SYSTEMD.call(UNIT, START, &("replace",)).await?;
        } else {
            SYSTEMD.call(UNIT, STOP, &("replace",)).await?;
            fs::create_dir_all(switch.parent().expect("it is in a folder"))?;
            fs::write(switch, "")?;
        }
        Ok(())
    }
}

async fn read(systemd: &Reader) -> bus::Result<bool> {
    if systemd.is_first() {
        // It only sends unit changes to those who ask. Asking twice is an error without effect.
        match systemd.call(MANAGER, SUBSCRIBE, &()).await {
            Err(Error::Failed(reason)) if !reason.contains("already subscribed") => {
                return Err(Error::Failed(reason));
            }
            Err(Error::Absent) => return Err(Error::Absent),
            _ => {}
        }
    }
    let unit: Unit = systemd.get(UNIT).await?;
    match (unit.load.as_str(), unit.active.as_str()) {
        ("not-found" | "masked", _) => Err(Error::Absent),
        ("loaded", "active" | "activating" | "reloading" | "refreshing") => Ok(true),
        ("loaded", "inactive" | "deactivating") => Ok(false),
        (load, active) => Err(Error::failed(format!("atowm-camera.service is {load} and {active}"))),
    }
}

#[cfg(test)]
pub(crate) const USES: &[&[bus::Use]] =
    &[<Unit as bus::Interface>::USES, &[SUBSCRIBE.uses(), START.uses(), STOP.uses()]];

/// Follow PipeWire until its connection ends.
async fn watch(live: &State<Reading<bool>>, screen: &State<bool>) -> Result<()> {
    let flags = gio::SubprocessFlags::STDOUT_PIPE | gio::SubprocessFlags::STDERR_SILENCE;
    let child = process::spawn(&process::launcher(flags), &["pw-dump", "--monitor", "--no-colors"])?;
    let output = gio::DataInputStream::new(&child.0.stdout_pipe().context("no output")?);
    let mut nodes = HashMap::new();
    let mut batch = String::new();
    while let Some(line) = output.read_line_utf8_future(glib::Priority::DEFAULT_IDLE).await? {
        batch.push_str(&line);
        // Each batch is one array of new, changed and removed objects.
        if line.starts_with(']') {
            for object in serde_json::from_str::<Vec<Value>>(&batch)? {
                apply(&mut nodes, &object);
            }
            live.set(Reading::Ready(used(&nodes, Source::Camera)));
            screen.set(used(&nodes, Source::Screen));
            batch.clear();
        }
    }
    Ok(())
}

#[derive(Clone, Copy, PartialEq)]
enum Source {
    Camera,
    Screen,
}

fn used(nodes: &HashMap<u64, Source>, source: Source) -> bool {
    nodes.values().any(|used| *used == source)
}

/// Keep the sources that run.
fn apply(nodes: &mut HashMap<u64, Source>, object: &Value) {
    let Some(id) = object["id"].as_u64() else { return };
    let info = &object["info"];
    if info["state"] != "running" {
        nodes.remove(&id);
    } else if object["type"] == "PipeWire:Interface:Node"
        && let Some(source) = source(&info["props"])
    {
        nodes.insert(id, source);
    }
}

fn source(properties: &Value) -> Option<Source> {
    let text = |name: &str| properties[name].as_str().unwrap_or_default();
    let portal = |name: &str| {
        ["xdpw-stream-", "xdph-", "xdg-desktop-portal"].iter().any(|start| text(name).starts_with(start))
    };
    if !matches!(text("media.class"), "Video/Source" | "Video/Source/Virtual") {
        return None;
    }
    let screen = matches!(text("media.role"), "Screen" | "ScreenCast")
        || ["media.name", "node.name", "application.name"].into_iter().any(portal);
    Some(if screen { Source::Screen } else { Source::Camera })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn only_a_running_source_counts() {
        let node = |id: u64, state: &str, name: &str| {
            json!({"id": id, "type": "PipeWire:Interface:Node", "info": {"state": state,
                "props": {"media.class": "Video/Source", "node.name": name}}})
        };
        let mut nodes = HashMap::new();
        let mut live = |object: &Value| {
            apply(&mut nodes, object);
            (used(&nodes, Source::Camera), used(&nodes, Source::Screen))
        };
        assert_eq!(live(&node(4, "running", "xdg-desktop-portal-hyprland")), (false, true));
        assert_eq!(live(&node(5, "suspended", "v4l2_input.usb")), (false, true));
        assert_eq!(live(&node(5, "running", "v4l2_input.usb")), (true, true));
        assert_eq!(live(&node(4, "idle", "xdg-desktop-portal-hyprland")), (true, false));
        assert_eq!(live(&json!({"id": 5, "info": null})), (false, false));
    }
}
