//! The built-in display's backlight. The kernel reports changes, and logind makes them.

use crate::{Reading, State, bus};
use anyhow::{Context, Result};
use glib::variant::ToVariant;
use std::{
    cell::{Cell, RefCell},
    fs::File,
    io::{Read, Seek},
    os::fd::AsRawFd,
    path::Path,
    rc::Rc,
};

#[derive(Clone, Default)]
pub struct Brightness {
    /// From 0 to 1.
    pub level: State<Reading<f64>>,
    device: Rc<RefCell<Option<(String, u32)>>>,
    wanted: Rc<Cell<Option<u32>>>,
    writing: Rc<Cell<bool>>,
}

fn number(file: &mut File) -> Option<u32> {
    let mut text = String::new();
    file.rewind().ok()?;
    file.read_to_string(&mut text).ok()?;
    text.trim().parse().ok()
}

/// Prefer the panel's own driver to a generic firmware interface.
fn find(root: &Path) -> Option<std::path::PathBuf> {
    let mut devices: Vec<_> = std::fs::read_dir(root).ok()?.flatten().map(|entry| entry.path()).collect();
    devices.sort_by_key(|path| {
        let kind = std::fs::read_to_string(path.join("type")).unwrap_or_default();
        (kind.trim() != "raw", path.clone())
    });
    devices.into_iter().next()
}

impl Brightness {
    pub fn follow() -> Self {
        let this = Self::default();
        if this.open(Path::new("/sys/class/backlight")).is_none() {
            this.level.set(Reading::Unavailable);
        }
        this
    }

    fn open(&self, root: &Path) -> Option<()> {
        let path = find(root)?;
        let max = number(&mut File::open(path.join("max_brightness")).ok()?).filter(|max| *max > 0)?;
        let mut file = File::open(path.join("actual_brightness")).ok()?;
        let publish = {
            let level = self.level.clone();
            move |value: u32| level.set(Reading::Ready(f64::from(value) / f64::from(max)))
        };
        publish(number(&mut file)?);
        let name = path.file_name()?.to_str()?.to_owned();
        *self.device.borrow_mut() = Some((name, max));
        // sysfs signals a changed attribute as priority data.
        let fd = file.as_raw_fd();
        glib_unix::unix_fd_add_local(fd, glib::IOCondition::PRI, move |_, _| {
            if let Some(value) = number(&mut file) {
                publish(value);
            }
            glib::ControlFlow::Continue
        });
        Some(())
    }

    /// Keep one write in flight, so a drag sends only its latest position.
    pub fn set(&self, level: f64) {
        let Some((_, max)) = *self.device.borrow() else {
            return;
        };
        // Zero turns some panels off.
        let value = (level.clamp(0.01, 1.0) * f64::from(max)).round().max(1.0) as u32;
        self.wanted.set(Some(value));
        if self.writing.replace(true) {
            return;
        }
        let this = self.clone();
        glib::spawn_future_local(async move {
            while let Some(value) = this.wanted.take() {
                if let Err(error) = this.write(value).await {
                    tracing::warn!(%error, "cannot change the brightness");
                }
            }
            this.writing.set(false);
        });
    }

    async fn write(&self, value: u32) -> Result<()> {
        let (name, _) = self.device.borrow().clone().context("There is no backlight")?;
        let session = bus::system(
            "org.freedesktop.login1",
            "/org/freedesktop/login1/session/auto",
            "org.freedesktop.login1.Session",
        )
        .await?;
        let arguments = ("backlight", name.as_str(), value).to_variant();
        bus::call(&session, "SetBrightness", Some(&arguments)).await?;
        Ok(())
    }
}
