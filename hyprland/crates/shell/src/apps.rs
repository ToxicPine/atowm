//! Installed applications, kept current by GIO's own monitor.

use atowm_services::State;
use gio_unix::DesktopAppInfo;
use gtk::{gio, glib, prelude::*};
use std::rc::Rc;

#[derive(Clone, Debug)]
pub struct App {
    pub name: String,
    pub description: String,
    pub icon: Option<gio::Icon>,
    info: DesktopAppInfo,
    haystack: String,
}

impl PartialEq for App {
    fn eq(&self, other: &Self) -> bool {
        self.info.equal(&other.info) && self.name == other.name
    }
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
        .map(|info| {
            let name = info.display_name().to_string();
            let generic = info.generic_name().map(String::from).unwrap_or_default();
            let description = info.description().map_or_else(|| generic.clone(), String::from);
            let keywords = info.keywords().join(" ");
            let haystack = format!("{name} {generic} {keywords} {description}").to_lowercase();
            Rc::new(App { icon: info.icon(), name, description, haystack, info })
        })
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
}

impl App {
    /// Match names first, then whole words anywhere, then any text.
    pub fn rank(&self, query: &str) -> Option<u8> {
        let name = self.name.to_lowercase();
        if name.starts_with(query) {
            Some(0)
        } else if name.split_whitespace().any(|word| word.starts_with(query)) {
            Some(1)
        } else if query.split_whitespace().all(|word| self.haystack.contains(word)) {
            Some(2)
        } else {
            None
        }
    }

    pub fn command(&self) -> Option<Vec<String>> {
        let line = self.info.commandline()?;
        let arguments = glib::shell_parse_argv(line).ok()?;
        let name = self.name.clone();
        let mut command = expand(arguments.iter().map(|text| text.to_string_lossy().into_owned()), &name);
        if self.info.boolean("Terminal") {
            command.splice(0..0, [atowm_core::model::TERMINAL.into(), "--".into()]);
        }
        (!command.is_empty()).then_some(command)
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
