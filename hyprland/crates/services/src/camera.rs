//! Cameras in PipeWire: whether applications can use them, and whether one does.

use crate::{Reading, State, bus, remote::Child};
use anyhow::{Context, Result};
use gio::prelude::*;
use serde_json::Value;
use std::{
    cell::RefCell, collections::HashMap, ffi::OsStr, io::ErrorKind, path::PathBuf, rc::Rc, time::Duration,
};

const SYSTEMD: &str = "org.freedesktop.systemd1";
const UNIT: &str = "/org/freedesktop/systemd1/unit/atowm_2dcamera_2eservice";
const RETRY: Duration = Duration::from_secs(5);

#[derive(Clone, Default)]
pub struct Camera {
    /// Whether applications can use the cameras. Unavailable without the user service.
    pub enabled: State<Reading<bool>>,
    /// Whether an application uses one now.
    pub live: State<bool>,
    unit: Rc<RefCell<Option<gio::DBusProxy>>>,
}

/// systemd checks this file whenever the service would start on its own.
fn switch() -> PathBuf {
    glib::user_state_dir().join("atowm/camera-disabled")
}

impl Camera {
    pub fn follow() -> Self {
        let this = Self::default();
        bus::start(&this.enabled, "the camera service", {
            let this = this.clone();
            async move {
                let manager =
                    bus::session(SYSTEMD, "/org/freedesktop/systemd1", &format!("{SYSTEMD}.Manager")).await?;
                // It only sends unit changes to those who ask.
                bus::call(&manager, "Subscribe", None).await?;
                let unit = bus::session(SYSTEMD, UNIT, &format!("{SYSTEMD}.Unit")).await?;
                bus::follow(&unit, &this.enabled, read);
                *this.unit.borrow_mut() = Some(unit);
                Ok(())
            }
        });
        let live = this.live.clone();
        glib::spawn_future_local(async move {
            loop {
                if let Err(error) = watch(&live).await {
                    tracing::debug!(%error, "cannot read PipeWire");
                }
                live.set(false);
                glib::timeout_future(RETRY).await;
            }
        });
        this
    }

    /// The file keeps the choice after a restart. The service applies it now.
    pub async fn enable(&self, on: bool) -> Result<()> {
        let unit = self.unit.borrow().clone().context("systemd is not reachable")?;
        let switch = switch();
        if on {
            match std::fs::remove_file(&switch) {
                Err(error) if error.kind() != ErrorKind::NotFound => return Err(error.into()),
                _ => {}
            }
        } else {
            std::fs::create_dir_all(switch.parent().expect("it is in a folder"))?;
            std::fs::write(&switch, "")?;
        }
        let mode = ("replace",).to_variant();
        bus::call(&unit, if on { "Start" } else { "Stop" }, Some(&mode)).await?;
        Ok(())
    }
}

fn read(unit: &gio::DBusProxy) -> Reading<bool> {
    let text = |name| bus::property::<String>(unit, name).unwrap_or_default();
    match (text("LoadState").as_str(), text("ActiveState").as_str()) {
        ("not-found" | "masked", _) => Reading::Unavailable,
        ("loaded", "active" | "activating" | "reloading") => Reading::Ready(true),
        ("loaded", "inactive" | "deactivating") => Reading::Ready(false),
        ("loaded", "failed") => Reading::Failed(String::new()),
        _ => Reading::Unknown,
    }
}

/// Follow PipeWire until its connection ends.
async fn watch(live: &State<bool>) -> Result<()> {
    let flags = gio::SubprocessFlags::STDOUT_PIPE | gio::SubprocessFlags::STDERR_SILENCE;
    let command = ["pw-dump", "--monitor", "--no-colors"].map(OsStr::new);
    let child = Child(gio::Subprocess::newv(&command, flags)?);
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
            live.set(nodes.values().any(|used| *used));
            batch.clear();
        }
    }
    Ok(())
}

fn apply(nodes: &mut HashMap<u64, bool>, object: &Value) {
    let Some(id) = object["id"].as_u64() else { return };
    let info = &object["info"];
    if info.is_null() {
        nodes.remove(&id);
    } else if object["type"] == "PipeWire:Interface:Node" && is_camera(&info["props"]) {
        nodes.insert(id, info["state"] == "running");
    }
}

/// The desktop portal publishes a shared screen as a video source too.
fn is_camera(properties: &Value) -> bool {
    let text = |name: &str| properties[name].as_str().unwrap_or_default();
    let portal = |name: &str| {
        ["xdpw-stream-", "xdph-", "xdg-desktop-portal"].iter().any(|start| text(name).starts_with(start))
    };
    matches!(text("media.class"), "Video/Source" | "Video/Source/Virtual")
        && !matches!(text("media.role"), "Screen" | "ScreenCast")
        && !["media.name", "node.name", "application.name"].into_iter().any(portal)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn only_a_running_camera_counts() {
        let node = |id: u64, state: &str, name: &str| {
            json!({"id": id, "type": "PipeWire:Interface:Node", "info": {"state": state,
                "props": {"media.class": "Video/Source", "node.name": name}}})
        };
        let mut nodes = HashMap::new();
        let mut live = |object: &Value| {
            apply(&mut nodes, object);
            nodes.values().any(|used| *used)
        };
        assert!(!live(&node(4, "running", "xdg-desktop-portal-hyprland")));
        assert!(!live(&node(5, "suspended", "v4l2_input.usb")));
        assert!(live(&node(5, "running", "v4l2_input.usb")));
        assert!(!live(&json!({"id": 5, "info": null})));
    }
}
