//! The brightness of each display. A built-in panel has a backlight in the kernel. Monitors take
//! DDC/CI requests over their own cable, through `ddcutil`.

use crate::{
    Reading, Refusals, State, Work, bus,
    process::{self, Failure},
};
use anyhow::{Context, Result, bail, ensure};
use futures_util::lock::Mutex;
use glib::variant::ToVariant;
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    fs::{self, File},
    io::{Read, Seek},
    os::fd::AsRawFd,
    path::{Path, PathBuf},
    rc::{Rc, Weak},
    time::Duration,
};

/// A monitor's own buttons send no event, so look again now and then.
const RECHECK: Duration = Duration::from_secs(60);
/// Do not keep asking one that never answers.
const GIVE_UP: Duration = Duration::from_secs(900);
const PATIENCE: Duration = Duration::from_secs(3);

/// A display on screen.
#[derive(Clone, Debug, PartialEq)]
pub struct Display {
    /// The connector, such as `DP-1`.
    pub output: String,
    pub name: String,
    pub builtin: bool,
    /// From 0 to 1. Unavailable without a way to set it.
    pub level: Reading<f64>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum Control {
    Backlight { folder: PathBuf, max: u32 },
    Ddc { bus: String, connector: PathBuf, edid: Vec<u8> },
}

struct Panel {
    control: Control,
    wanted: Cell<Option<f64>>,
    writing: Cell<bool>,
    /// The range a monitor reports. Zero before the first answer.
    range: Cell<u32>,
    watch: Cell<Option<glib::SourceId>>,
    work: RefCell<Option<Work>>,
}

impl Drop for Panel {
    fn drop(&mut self) {
        if let Some(watch) = self.watch.take() {
            watch.remove();
        }
    }
}

#[derive(Clone, Default)]
pub struct Brightness {
    pub displays: State<Vec<Display>>,
    pub refusals: Refusals,
    panels: Rc<RefCell<HashMap<String, Rc<Panel>>>>,
    /// Some graphics cards mix up requests to several monitors.
    cable: Rc<Mutex<()>>,
}

fn number(file: &mut File) -> Option<u32> {
    let mut text = String::new();
    file.rewind().ok()?;
    file.read_to_string(&mut text).ok()?;
    text.trim().parse().ok()
}

/// More than one would be a guess.
fn only<T>(found: impl IntoIterator<Item = T>) -> Option<T> {
    let mut found = found.into_iter();
    found.next().filter(|_| found.next().is_none())
}

fn folders(root: &Path) -> Vec<PathBuf> {
    fs::read_dir(root).map(|all| all.flatten().map(|entry| entry.path()).collect()).unwrap_or_default()
}

/// The part of a connector's name after its card, such as `eDP-1` of `card1-eDP-1`.
fn output(connector: &Path) -> &str {
    let name = connector.file_name().and_then(|name| name.to_str()).unwrap_or_default();
    name.split_once('-').map_or("", |(_, output)| output)
}

fn builtin(output: &str) -> bool {
    ["eDP-", "LVDS-", "DSI-"].iter().any(|kind| output.starts_with(kind))
}

/// Where the kernel keeps displays and backlights.
struct Kernel {
    drm: PathBuf,
    backlights: PathBuf,
}

impl Kernel {
    fn system() -> Self {
        Self { drm: "/sys/class/drm".into(), backlights: "/sys/class/backlight".into() }
    }

    fn connectors(&self) -> Vec<PathBuf> {
        let mut all = folders(&self.drm);
        all.retain(|path| {
            fs::read_to_string(path.join("status")).is_ok_and(|text| text.trim() == "connected")
        });
        all
    }

    fn control(&self, wanted: &str) -> Option<Control> {
        // Two cards can have a connector of the same name.
        let connector = only(self.connectors().into_iter().filter(|path| output(path) == wanted))?;
        if builtin(wanted) {
            let folder = self.backlight(&connector)?;
            let max = number(&mut File::open(folder.join("max_brightness")).ok()?).filter(|max| *max > 0)?;
            return Some(Control::Backlight { folder, max });
        }
        let edid = fs::read(connector.join("edid")).ok().filter(|edid| !edid.is_empty())?;
        Some(Control::Ddc { bus: bus_of(&connector)?, connector, edid })
    }

    /// Drivers register a backlight under its connector, under the graphics card, or on their own.
    fn backlight(&self, connector: &Path) -> Option<PathBuf> {
        let providers: Vec<(PathBuf, PathBuf)> = folders(&self.backlights)
            .into_iter()
            .filter_map(|path| Some((path.canonicalize().ok()?, path)))
            .collect();
        let under = |root: &Path| -> Vec<PathBuf> {
            providers
                .iter()
                .filter(|(real, _)| real.starts_with(root))
                .map(|(_, path)| path.clone())
                .collect()
        };
        let direct = under(&connector.canonicalize().ok()?);
        if !direct.is_empty() {
            return only(direct);
        }
        only(self.connectors().into_iter().filter(|path| builtin(output(path))))?;
        let card = connector.file_name()?.to_str()?.split('-').next()?;
        let near =
            self.drm.join(card).join("device").canonicalize().map(|card| under(&card)).unwrap_or_default();
        only(if near.is_empty() { providers.into_iter().map(|(_, path)| path).collect() } else { near })
    }
}

fn bus_of(connector: &Path) -> Option<String> {
    let adapter = match connector.join("ddc").canonicalize() {
        Ok(adapter) => adapter,
        Err(_) => {
            let is_bus = |path: &PathBuf| {
                path.file_name().is_some_and(|name| name.to_string_lossy().starts_with("i2c-"))
            };
            only(folders(connector).into_iter().filter(is_bus))?
        }
    };
    let bus = adapter.file_name()?.to_str()?.strip_prefix("i2c-")?;
    bus.bytes().all(|byte| byte.is_ascii_digit()).then(|| bus.to_owned())
}

/// `VCP 10 C 75 100`: the current value and the highest one. None if it has no brightness.
fn vcp(text: &str) -> Result<Option<(u32, u32)>> {
    if text.lines().any(|line| line == "VCP 10 ERR") {
        return Ok(None);
    }
    let found = text.lines().find_map(|line| {
        let mut words = line.strip_prefix("VCP 10 C ")?.split(' ').map(str::parse);
        let (value, max) = (words.next()?.ok()?, words.next()?.ok()?);
        (max > 0 && value <= max).then_some((value, max))
    });
    found.context("The display gave an unknown answer").map(Some)
}

impl Brightness {
    /// Follow these displays, given as connectors and names, and forget all others.
    pub fn follow(&self, present: &[(String, String)]) {
        let kernel = Kernel::system();
        let mut kept = std::mem::take(&mut *self.panels.borrow_mut());
        let before = self.displays.get();
        let mut added = Vec::new();
        let displays = present.iter().map(|(output, name)| {
            let old = before.iter().find(|display| display.output == *output);
            let level = match (kernel.control(output), kept.remove(output)) {
                (None, _) => Reading::Unavailable,
                (Some(control), Some(panel)) if panel.control == control => {
                    self.panels.borrow_mut().insert(output.clone(), panel);
                    old.map_or(Reading::Unknown, |old| old.level.clone())
                }
                (Some(control), _) => {
                    added.push((output.clone(), control));
                    Reading::Unknown
                }
            };
            Display { output: output.clone(), name: name.clone(), builtin: builtin(output), level }
        });
        let displays = displays.collect();
        self.displays.set(displays);
        for (output, control) in added {
            self.add(output, control);
        }
    }

    fn add(&self, output: String, control: Control) {
        let panel = Rc::new(Panel {
            control,
            wanted: Cell::default(),
            writing: Cell::default(),
            range: Cell::default(),
            watch: Cell::default(),
            work: RefCell::default(),
        });
        self.panels.borrow_mut().insert(output.clone(), Rc::clone(&panel));
        match &panel.control {
            Control::Backlight { folder, max } => {
                let watched = self.watch(&output, &panel, folder, *max);
                match watched {
                    Ok(source) => panel.watch.set(Some(source)),
                    Err(error) => self.publish(&output, Reading::Failed(error.to_string())),
                }
            }
            Control::Ddc { .. } => {
                panel.work.replace(Some(self.poll(output, Rc::downgrade(&panel), Duration::ZERO)));
            }
        }
    }

    fn poll(&self, output: String, panel: Weak<Panel>, first: Duration) -> Work {
        let (this, mut pause) = (self.clone(), first);
        Work::spawn(async move {
            loop {
                if !pause.is_zero() {
                    glib::timeout_future(pause).await;
                }
                pause = pause.max(RECHECK);
                let Some(panel) = panel.upgrade() else { return };
                if panel.writing.get() {
                    continue;
                }
                let answer = this.ask(&panel, None).await;
                pause = if answer.is_ok() { RECHECK } else { (pause * 2).min(GIVE_UP) };
                if !panel.writing.get() {
                    this.settle(&output, answer);
                }
            }
        })
    }

    /// The kernel reports every change, whoever made it.
    fn watch(&self, output: &str, panel: &Rc<Panel>, folder: &Path, max: u32) -> Result<glib::SourceId> {
        let mut file = File::open(folder.join("actual_brightness"))?;
        let (this, output) = (self.clone(), output.to_owned());
        let level = move |value: u32| Reading::Ready(f64::from(value) / f64::from(max));
        this.publish(&output, level(number(&mut file).context("The backlight reported no level")?));
        let panel = Rc::downgrade(panel);
        // sysfs signals a changed attribute as priority data.
        let fd = file.as_raw_fd();
        Ok(glib_unix::unix_fd_add_local(fd, glib::IOCondition::PRI, move |_, _| {
            if let Some(value) = number(&mut file) {
                this.publish(&output, level(value));
                return glib::ControlFlow::Continue;
            }
            // Without its device the file stays readable for ever.
            this.publish(&output, Reading::Unavailable);
            if let Some(panel) = panel.upgrade() {
                panel.watch.take();
            }
            glib::ControlFlow::Break
        }))
    }

    fn publish(&self, output: &str, level: Reading<f64>) {
        self.displays.update(|displays| {
            if let Some(display) = displays.iter_mut().find(|display| display.output == output) {
                display.level = level;
            }
        });
    }

    /// A monitor can miss a request, so an error does not replace the last level.
    fn settle(&self, output: &str, answer: Result<Reading<f64>>) {
        match answer {
            Ok(level) => self.publish(output, level),
            Err(error) => {
                tracing::debug!(%error, output, "a monitor did not report its brightness");
                let known = self.displays.with(|displays| {
                    displays.iter().any(|it| it.output == output && it.level.ready().is_some())
                });
                if !known {
                    self.publish(output, Reading::Failed(error.to_string()));
                }
            }
        }
    }

    /// Keep one write in flight, so a drag sends only its latest position.
    pub fn set(&self, output: &str, level: f64) {
        let Some(panel) = self.panels.borrow().get(output).cloned() else { return };
        // Zero turns some panels off.
        panel.wanted.set(Some(level.clamp(0.01, 1.0)));
        if panel.writing.replace(true) {
            return;
        }
        let (this, output) = (self.clone(), output.to_owned());
        glib::spawn_future_local(async move {
            while let Some(level) = panel.wanted.take() {
                match &panel.control {
                    Control::Backlight { folder, max } => {
                        if let Err(error) = dim(folder, *max, level).await {
                            this.refusals.report(error);
                        }
                    }
                    Control::Ddc { .. } => {
                        let answer = this.ask(&panel, Some(level)).await;
                        let newer = panel.wanted.take();
                        if newer.is_none() {
                            if let Err(error) = &answer {
                                this.refusals.report(error);
                            }
                            this.settle(&output, answer);
                        }
                        panel.wanted.set(newer);
                    }
                }
            }
            panel.writing.set(false);
            if matches!(panel.control, Control::Ddc { .. }) {
                // It had stopped asking so often if the monitor was away.
                panel.work.replace(Some(this.poll(output, Rc::downgrade(&panel), RECHECK)));
            }
        });
    }

    /// Read a monitor's brightness, after setting it if asked to.
    async fn ask(&self, panel: &Panel, level: Option<f64>) -> Result<Reading<f64>> {
        let Control::Ddc { bus, connector, edid } = &panel.control else { bail!("Not a monitor") };
        let _turn = self.cable.lock().await;
        // The bus outlives the monitor. Never dim one that took its place.
        ensure!(fs::read(connector.join("edid")).is_ok_and(|now| now == *edid), "The display has changed");
        let read = || async { ddcutil(bus, &["getvcp", "10"]).await };
        if let Some(level) = level {
            let max = match panel.range.get() {
                0 => match vcp(&read().await?)? {
                    Some((_, max)) => max,
                    None => return Ok(Reading::Unavailable),
                },
                max => max,
            };
            let value = (level * f64::from(max)).round().max(1.0) as u32;
            ddcutil(bus, &["--noverify", "setvcp", "10", &value.to_string()]).await?;
        }
        let Some((value, max)) = vcp(&read().await?)? else { return Ok(Reading::Unavailable) };
        panel.range.set(max);
        Ok(Reading::Ready(f64::from(value) / f64::from(max)))
    }
}

async fn ddcutil(bus: &str, words: &[&str]) -> Result<String> {
    let command = [&["ddcutil", "--bus", bus, "--terse"], words].concat();
    let output = match process::run(&command, &[("LC_ALL", "C")], "", Some(PATIENCE)).await {
        Err(Failure::TimedOut) => bail!("The display did not answer"),
        output => output?,
    };
    let unsupported = output.text.contains("VCP 10 ERR");
    ensure!(output.code == 0 || unsupported, "{}", output.errors.lines().next().unwrap_or("ddcutil failed"));
    Ok(output.text)
}

async fn dim(folder: &Path, max: u32, level: f64) -> Result<()> {
    let name = folder.file_name().and_then(|name| name.to_str()).context("There is no backlight")?;
    let session = bus::system(
        "org.freedesktop.login1",
        "/org/freedesktop/login1/session/auto",
        "org.freedesktop.login1.Session",
    )
    .await?;
    let value = (level * f64::from(max)).round().max(1.0) as u32;
    bus::call(&session, "SetBrightness", Some(&("backlight", name, value).to_variant())).await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    #[test]
    fn controls_a_display_only_through_its_own_hardware() {
        let root = std::env::temp_dir().join(format!("atowm-brightness-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let kernel = Kernel { drm: root.join("drm"), backlights: root.join("backlight") };
        let connector = |name: &str| {
            let folder = root.join("card/drm").join(name);
            fs::create_dir_all(&folder).unwrap();
            fs::write(folder.join("status"), "connected\n").unwrap();
            fs::write(folder.join("edid"), name).unwrap();
            fs::create_dir_all(&kernel.drm).unwrap();
            symlink(&folder, kernel.drm.join(name)).unwrap();
            folder
        };
        let backlight = |parent: &Path, name: &str| {
            fs::create_dir_all(parent.join(name)).unwrap();
            fs::write(parent.join(name).join("max_brightness"), "400\n").unwrap();
            fs::create_dir_all(&kernel.backlights).unwrap();
            symlink(parent.join(name), kernel.backlights.join(name)).unwrap();
        };
        let panel = connector("card1-eDP-1");
        assert_eq!(kernel.control("eDP-1"), None);
        backlight(&root.join("platform"), "acpi");
        assert!(matches!(kernel.control("eDP-1"), Some(Control::Backlight { max: 400, .. })));
        // The driver's own is certain. The firmware's was the only choice.
        backlight(&panel, "native");
        let Some(Control::Backlight { folder, .. }) = kernel.control("eDP-1") else { panic!() };
        assert!(folder.ends_with("native"));

        let monitor = connector("card1-DP-1");
        assert_eq!(kernel.control("DP-1"), None);
        fs::create_dir_all(monitor.join("i2c-7")).unwrap();
        assert!(matches!(kernel.control("DP-1"), Some(Control::Ddc { bus, .. }) if bus == "7"));
        connector("card2-DP-1");
        assert_eq!(kernel.control("DP-1"), None);
        fs::remove_dir_all(root).unwrap();

        assert_eq!(vcp("VCP 10 C 75 100\n").unwrap(), Some((75, 100)));
        assert_eq!(vcp("VCP 10 ERR\n").unwrap(), None);
        assert!(vcp("").is_err());
    }
}
