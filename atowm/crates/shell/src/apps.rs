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
    /// What its windows call themselves, if that is not its ID.
    class: Option<String>,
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
    pub fn sender(&self, id: &str, name: &str) -> Option<Rc<App>> {
        let find =
            |which: &dyn Fn(&App) -> bool| self.list.with(|list| list.iter().find(|app| which(app)).cloned());
        // Launchers leave some applications out, but those have a desktop entry as well.
        find(&|app| app.id.strip_suffix(".desktop") == Some(id))
            .or_else(|| entry(id).map(|info| Rc::new(app(&info))))
            .or_else(|| find(&|app| app.name == name))
    }

    /// The icon for the ID that a window gives itself. It usually names a desktop entry.
    pub fn icon(&self, id: &str) -> Option<gio::Icon> {
        entry(id)?.icon()
    }
}

/// The desktop entry with this ID, or in lower case.
fn entry(id: &str) -> Option<DesktopAppInfo> {
    let name = id.strip_suffix(".desktop").unwrap_or(id);
    if name.is_empty() || name.contains('/') {
        return None;
    }
    [name, &name.to_lowercase()].into_iter().find_map(|name| DesktopAppInfo::new(&format!("{name}.desktop")))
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

/// The command that opens a web address in the user's browser.
pub fn browser(address: &str) -> Result<Vec<String>> {
    let scheme = address.split_once(':').context("not an address")?.0;
    let info = gio::AppInfo::default_for_uri_scheme(scheme).and_downcast::<DesktopAppInfo>();
    let info = info.context("no application opens web pages")?;
    run(&info, &info.display_name(), Some(address)).context("its desktop entry has no command")
}

fn app(info: &DesktopAppInfo) -> App {
    let name = info.display_name().to_string();
    let generic = info.generic_name().map(String::from).unwrap_or_default();
    let description = info.description().map_or_else(|| generic.clone(), String::from);
    let keywords = info.keywords().join(" ");
    App {
        id: info.id().map(String::from).unwrap_or_default(),
        icon: info.icon().and_then(|icon| IconExt::to_string(&icon)).map(String::from),
        class: info.startup_wm_class().map(String::from),
        command: run(info, &name, None),
        folder: info.string("Path").map(String::from).filter(|path| !path.is_empty()),
        works_remotely: info.has_key(REMOTE_BACKEND) && info.boolean(REMOTE_BACKEND),
        haystack: format!("{name} {generic} {keywords} {description}").to_lowercase(),
        name,
        description,
    }
}

fn run(info: &DesktopAppInfo, name: &str, address: Option<&str>) -> Option<Vec<String>> {
    let arguments = glib::shell_parse_argv(info.commandline()?).ok()?;
    let mut command = expand(arguments.iter().map(|text| text.to_string_lossy().into_owned()), name, address);
    if info.boolean("Terminal") {
        command.splice(0..0, [atowm_core::model::TERMINAL.into(), "--".into()]);
    }
    (!command.is_empty()).then_some(command)
}

impl App {
    pub fn rank(&self, query: &str) -> Option<u8> {
        rank(&self.name, &self.haystack, query)
    }

    /// Whether a window that calls itself this belongs to it.
    pub fn has_window(&self, class: &str) -> bool {
        let id = self.id.strip_suffix(".desktop").unwrap_or(&self.id);
        !class.is_empty()
            && [Some(id), self.class.as_deref()]
                .into_iter()
                .flatten()
                .any(|own| own.eq_ignore_ascii_case(class))
    }

    pub fn icon(&self) -> Option<gio::Icon> {
        gio::Icon::for_string(self.icon.as_ref()?).ok()
    }
}

/// Fill in the desktop entry's field codes for a launch without files, but perhaps with an address.
fn expand(arguments: impl Iterator<Item = String>, name: &str, mut address: Option<&str>) -> Vec<String> {
    let mut out = Vec::new();
    for argument in arguments {
        match argument.as_str() {
            "%u" | "%U" if address.is_some() => out.extend(address.take().map(str::to_owned)),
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
    out.extend(address.map(str::to_owned));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn expands_field_codes() {
        let with =
            |list: &[&str], address| expand(list.iter().map(|text| text.to_string()), "My App", address);
        let expanded = |list| with(list, None);
        assert_eq!(expanded(&["app", "--name", "%c", "%U"]), ["app", "--name", "My App"]);
        assert_eq!(expanded(&["app", "--file=%f", "100%%"]), ["app", "--file=", "100%"]);
        assert_eq!(with(&["web", "%U", "--new"], Some("https://a")), ["web", "https://a", "--new"]);
        assert_eq!(with(&["web"], Some("https://a")), ["web", "https://a"]);
    }
}
