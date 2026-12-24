//! Installed applications, kept current by GIO's own monitor.

use anyhow::{Context, Result};
use atowm_services::State;
use gio_unix::DesktopAppInfo;
use gtk::{gio, glib, prelude::*};
use std::rc::Rc;

const REMOTE_BACKEND: &str = "X-Atowm-RemoteBackend";

#[derive(Debug, PartialEq)]
pub struct App {
    /// The name of its desktop entry.
    pub id: String,
    pub name: String,
    pub description: String,
    /// As GIO writes icons down.
    icon: Option<String>,
    /// Nothing if its desktop entry makes no sense.
    pub command: Option<Vec<String>>,
    /// The folder that its desktop entry asks for.
    pub folder: Option<String>,
    /// It opens its interface here, but works on the server of an SSH workspace.
    pub works_remotely: bool,
    haystack: String,
}

#[derive(Clone)]
pub struct Apps {
    pub list: State<Vec<Rc<App>>>,
    _monitor: gio::AppInfoMonitor,
}

fn read() -> Vec<Rc<App>> {
    let mut apps: Vec<_> = gio::AppInfo::all()
        .into_iter()
        .filter(|info| info.should_show())
        .filter_map(|info| info.downcast::<DesktopAppInfo>().ok())
        .map(|info| Rc::new(app(&info)))
        .collect();
    apps.sort_by_cached_key(|app| glib::casefold(&app.name));
    apps
}

impl Apps {
    pub fn follow() -> Self {
        let list = State::new(Vec::new());
        // Reading every desktop entry takes a moment. Let the first frame go ahead of it.
        let first = list.clone();
        glib::idle_add_local_full(glib::Priority::LOW, move || {
            first.set(read());
            glib::ControlFlow::Break
        });
        let monitor = gio::AppInfoMonitor::get();
        let changed = list.clone();
        monitor.connect_changed(move |_| changed.set(read()));
        Self { list, _monitor: monitor }
    }

    /// The application that a notification comes from, by its desktop entry or else its name.
    pub fn sender(&self, id: &str, name: &str) -> Option<gio::Icon> {
        let named = || self.list.with(|list| list.iter().find(|app| app.name == name)?.icon());
        self.icon(id).or_else(named)
    }

    /// The icon for the ID that a window gives itself. It usually names a desktop entry.
    pub fn icon(&self, id: &str) -> Option<gio::Icon> {
        let name = id.strip_suffix(".desktop").unwrap_or(id);
        if name.is_empty() || name.contains('/') {
            return None;
        }
        [name, &name.to_lowercase()]
            .into_iter()
            .find_map(|name| DesktopAppInfo::new(&format!("{name}.desktop"))?.icon())
    }
}

/// Match names first, then whole words anywhere, then any text.
pub fn rank(name: &str, haystack: &str, query: &str) -> Option<u8> {
    let name = name.to_lowercase();
    if name.starts_with(query) {
        Some(0)
    } else if name.split_whitespace().any(|word| word.starts_with(query)) {
        Some(1)
    } else if query.split_whitespace().all(|word| name.contains(word) || haystack.contains(word)) {
        Some(2)
    } else {
        None
    }
}

/// The command of an installed application, shown in menus or not.
pub fn command(desktop: &str) -> Result<Vec<String>> {
    let info = DesktopAppInfo::new(desktop).context("no such desktop entry")?;
    app(&info).command.context("its desktop entry has no command")
}

fn app(info: &DesktopAppInfo) -> App {
    let name = info.display_name().to_string();
    let generic = info.generic_name().map(String::from).unwrap_or_default();
    let description = info.description().map_or_else(|| generic.clone(), String::from);
    let keywords = info.keywords().join(" ");
    App {
        id: info.id().map(String::from).unwrap_or_default(),
        icon: info.icon().and_then(|icon| IconExt::to_string(&icon)).map(String::from),
        command: run(info, &name),
        folder: info.string("Path").map(String::from).filter(|path| !path.is_empty()),
        works_remotely: info.has_key(REMOTE_BACKEND) && info.boolean(REMOTE_BACKEND),
        haystack: format!("{name} {generic} {keywords} {description}").to_lowercase(),
        name,
        description,
    }
}

fn run(info: &DesktopAppInfo, name: &str) -> Option<Vec<String>> {
    let arguments = glib::shell_parse_argv(info.commandline()?).ok()?;
    let mut command = expand(arguments.iter().map(|text| text.to_string_lossy().into_owned()), name);
    if info.boolean("Terminal") {
        command.splice(0..0, [atowm_core::model::TERMINAL.into(), "--".into()]);
    }
    (!command.is_empty()).then_some(command)
}

impl App {
    pub fn rank(&self, query: &str) -> Option<u8> {
        rank(&self.name, &self.haystack, query)
    }

    pub fn icon(&self) -> Option<gio::Icon> {
        gio::Icon::for_string(self.icon.as_ref()?).ok()
    }
}

/// Fill in the desktop entry's field codes for a launch without files.
fn expand(arguments: impl Iterator<Item = String>, name: &str) -> Vec<String> {
    let mut out = Vec::new();
    for argument in arguments {
        match argument.as_str() {
            "%f" | "%F" | "%u" | "%U" | "%i" | "%k" | "%d" | "%D" | "%n" | "%N" | "%v" | "%m" => {}
            "%c" => out.push(name.to_owned()),
            _ => {
                let mut text = String::with_capacity(argument.len());
                let mut characters = argument.chars();
                while let Some(character) = characters.next() {
                    if character != '%' {
                        text.push(character);
                    } else if characters.next() == Some('%') {
                        text.push('%');
                    }
                }
                out.push(text);
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn expands_field_codes() {
        let expanded = |list: &[&str]| expand(list.iter().map(|text| text.to_string()), "My App");
        assert_eq!(expanded(&["app", "--name", "%c", "%U"]), ["app", "--name", "My App"]);
        assert_eq!(expanded(&["app", "--file=%f", "100%%"]), ["app", "--file=", "100%"]);
    }
}
